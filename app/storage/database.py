import json
import sqlite3
import threading
import zlib
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import numpy as np

from app.storage.crypto_utils import Cipher, load_or_create_key, hash_password
from app.storage.audit_chain import append_audit, verify_audit_chain


def pack_vector_zlib(vec: np.ndarray) -> bytes:
    raw = np.asarray(vec, dtype="float32").tobytes()
    return zlib.compress(raw, level=6)


def unpack_vector_zlib(blob: bytes) -> np.ndarray:
    raw = zlib.decompress(blob)
    return np.frombuffer(raw, dtype="float32").copy()


def pack_telemetry_binary(block_idx: int, t_start: float, mean_v: float, rms_v: float, flags: int = 0) -> bytes:
    return zlib.compress(
        f"{block_idx}|{t_start:.6f}|{mean_v:.6f}|{rms_v:.6f}|{flags}".encode("utf-8"), level=6
    )


class Database:
    def __init__(self, db_path: str = "lab4_security.db", key_path: str = "lab4_master.key"):
        self.db_path = db_path
        self._local = threading.local()
        key = load_or_create_key(key_path)
        self.cipher = Cipher(key)
        self.init_schema()

    def _conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(
                self.db_path,
                timeout=10.0,
                check_same_thread=False,
            )
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.execute("PRAGMA secure_delete = ON")
            self._local.conn = conn
        return conn

    def init_schema(self):
        schema_path = Path(__file__).parent / "schema.sql"
        sql = schema_path.read_text(encoding="utf-8")
        with self.tx() as conn:
            conn.executescript(sql)

    @contextmanager
    def tx(self):
        conn = self._conn()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    def close(self):
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            try:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                conn.close()
            finally:
                self._local.conn = None

    # ---------- Пользователи и профили ----------
    def create_user(self, login, role, password, email=None, totp_secret=None):
        ph = hash_password(password)
        email_enc = self.cipher.encrypt_str(email) if email else None
        totp_enc = self.cipher.encrypt_str(totp_secret) if totp_secret else None
        with self.tx() as conn:
            cur = conn.execute(
                "INSERT INTO users(login, role, password_hash, email_encrypted, totp_secret_encrypted) "
                "VALUES (?,?,?,?,?)",
                (login, role, ph, email_enc, totp_enc)
            )
            uid = cur.lastrowid
            append_audit(conn.cursor(), uid, "create_user", "users", uid, {"login": login, "role": role})
            return uid

    def save_profile(self, user_id, focus, memory, reflection, risk, persistence, tag):
        with self.tx() as conn:
            conn.execute(
                "INSERT INTO profiles(user_id, focus, memory, reflection, risk, persistence, tag) "
                "VALUES (?,?,?,?,?,?,?) "
                "ON CONFLICT(user_id) DO UPDATE SET focus=excluded.focus, memory=excluded.memory, "
                "reflection=excluded.reflection, risk=excluded.risk, persistence=excluded.persistence, "
                "tag=excluded.tag, updated_at=CURRENT_TIMESTAMP",
                (user_id, focus, memory, reflection, risk, persistence, tag)
            )
            append_audit(conn.cursor(), user_id, "save_profile", "profiles", user_id, {"tag": tag})

    # ---------- Методички и RAG-чанки ----------
    def add_method_doc(self, filename, sha256, doc_type, uploaded_by=None):
        with self.tx() as conn:
            cur = conn.execute(
                "INSERT INTO method_docs(filename, sha256, doc_type, uploaded_by) VALUES (?,?,?,?)",
                (filename, sha256, doc_type, uploaded_by)
            )
            did = cur.lastrowid
            append_audit(conn.cursor(), uploaded_by, "upload_doc", "method_docs", did, {"filename": filename})
            return did

    def add_chunk(self, doc_id, chunk_index, chunk_mode, chunk_text, embedding_vec: np.ndarray):
        blob = pack_vector_zlib(embedding_vec)
        with self.tx() as conn:
            cur = conn.execute(
                "INSERT INTO method_chunks(doc_id, chunk_index, chunk_mode, chunk_text, embedding_dim, embedding_blob) "
                "VALUES (?,?,?,?,?,?)",
                (doc_id, chunk_index, chunk_mode, chunk_text, int(len(embedding_vec)), blob)
            )
            return cur.lastrowid

    def load_chunk_vectors(self):
        with self.tx() as conn:
            rows = conn.execute("SELECT id, embedding_blob FROM method_chunks ORDER BY id").fetchall()
        return [(r["id"], unpack_vector_zlib(r["embedding_blob"])) for r in rows]

    # ---------- Ошибки, задания, решения, верификация ----------
    def add_error_pattern(self, code, title, defect_type, difficulty, misconception, template_code, suitable_tags):
        with self.tx() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO error_patterns(code, title, defect_type, difficulty, misconception, template_code, suitable_tags) "
                "VALUES (?,?,?,?,?,?,?)",
                (code, title, defect_type, difficulty, misconception, template_code, ",".join(suitable_tags))
            )

    def add_task(self, pattern_code, profile_tag, draft_text, source_chunk_id, status="draft", user_id=None):
        with self.tx() as conn:
            cur = conn.execute(
                "INSERT INTO tasks(pattern_code, profile_tag, draft_text, source_chunk_id, status) "
                "VALUES (?,?,?,?,?)",
                (pattern_code, profile_tag, draft_text, source_chunk_id, status)
            )
            tid = cur.lastrowid
            append_audit(conn.cursor(), user_id, "generate_task", "tasks", tid, {"pattern": pattern_code})
            return tid

    def add_submission(self, task_id, student_id, code_text, auto_passed, score=None):
        with self.tx() as conn:
            cur = conn.execute(
                "INSERT INTO submissions(task_id, student_id, code_text, auto_passed, score) VALUES (?,?,?,?,?)",
                (task_id, student_id, code_text, int(auto_passed), score)
            )
            sid = cur.lastrowid
            append_audit(conn.cursor(), student_id, "submit_code", "submissions", sid, {"task_id": task_id})
            return sid

    def add_review(self, submission_id, criticality, comment, source, user_id=None):
        enc_comment = self.cipher.encrypt_str(comment)
        with self.tx() as conn:
            cur = conn.execute(
                "INSERT INTO reviews(submission_id, criticality, comment_encrypted, source) VALUES (?,?,?,?)",
                (submission_id, criticality, enc_comment, source)
            )
            rid = cur.lastrowid
            append_audit(conn.cursor(), user_id, "add_review", "reviews", rid, {"criticality": criticality})
            return rid

    def add_verification(self, task_id, reviewer_id, decision, comment=""):
        enc_comment = self.cipher.encrypt_str(comment)
        with self.tx() as conn:
            cur = conn.execute(
                "INSERT INTO verifications(task_id, reviewer_id, decision, comment_encrypted) VALUES (?,?,?,?)",
                (task_id, reviewer_id, decision, enc_comment)
            )
            vid = cur.lastrowid
            conn.execute("UPDATE tasks SET status=? WHERE id=?", (decision if decision in ("accepted","rejected") else "draft", task_id))
            append_audit(conn.cursor(), reviewer_id, "verify_task", "verifications", vid, {"decision": decision})
            return vid

    # ---------- Секреты и телеметрия ----------
    def set_secret(self, name, value, user_id=None):
        enc = self.cipher.encrypt_str(value)
        with self.tx() as conn:
            conn.execute(
                "INSERT INTO secrets_vault(name, value_encrypted) VALUES (?,?) "
                "ON CONFLICT(name) DO UPDATE SET value_encrypted=excluded.value_encrypted, updated_at=CURRENT_TIMESTAMP",
                (name, enc)
            )
            append_audit(conn.cursor(), user_id, "set_secret", "secrets_vault", None, {"name": name})

    def get_secret(self, name):
        with self.tx() as conn:
            row = conn.execute("SELECT value_encrypted FROM secrets_vault WHERE name=?", (name,)).fetchone()
        return self.cipher.decrypt_str(row["value_encrypted"]) if row else None

    def add_telemetry_block(self, block_idx, t_start, mean_v, rms_v, flags=0):
        with self.tx() as conn:
            conn.execute(
                "INSERT INTO telemetry_blocks(block_idx, t_start, mean_volts, rms_volts, flags) VALUES (?,?,?,?,?)",
                (block_idx, t_start, mean_v, rms_v, flags)
            )

    def health_report(self):
        with self.tx() as conn:
            page_count = conn.execute("PRAGMA page_count").fetchone()[0]
            page_size = conn.execute("PRAGMA page_size").fetchone()[0]
            journal_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            fk = conn.execute("PRAGMA foreign_keys").fetchone()[0]
            audit = verify_audit_chain(conn)
            tables = ["users", "profiles", "method_docs", "method_chunks", "error_patterns",
                      "tasks", "submissions", "reviews", "verifications", "telemetry_blocks",
                      "secrets_vault", "audit_log"]
            counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}
        return {
            "db_path": self.db_path,
            "db_size_bytes": page_count * page_size,
            "journal_mode": journal_mode,
            "foreign_keys": bool(fk),
            "crypto_backend": self.cipher.backend,
            "audit_chain": audit,
            "table_counts": counts,
        }