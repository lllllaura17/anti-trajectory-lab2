import hashlib
import json


GENESIS_HASH = "0" * 64


def compute_record_hash(prev_hash: str, user_id, action: str, entity: str,
                        entity_id, payload_json: str, created_at: str) -> str:
    raw = "|".join([
        prev_hash,
        str(user_id),
        str(action),
        str(entity),
        str(entity_id),
        str(payload_json or ""),
        str(created_at),
    ])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def append_audit(cur, user_id, action: str, entity: str, entity_id=None, payload=None):
    payload_json = json.dumps(payload, ensure_ascii=False, sort_keys=True) if payload is not None else ""
    row = cur.execute("SELECT record_hash FROM audit_log ORDER BY id DESC LIMIT 1").fetchone()
    prev_hash = row[0] if row else GENESIS_HASH
    created_at = __import__("datetime").datetime.utcnow().isoformat(timespec="seconds")
    rec_hash = compute_record_hash(prev_hash, user_id, action, entity, entity_id, payload_json, created_at)
    cur.execute(
        "INSERT INTO audit_log(user_id, action, entity, entity_id, payload_json, prev_hash, record_hash, created_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (user_id, action, entity, entity_id, payload_json, prev_hash, rec_hash, created_at)
    )
    return rec_hash


def verify_audit_chain(conn):
    """
    Проверяет всю хеш-цепочку audit_log.
    Возвращает dict: valid, checked, first_bad_id, reason.
    """
    cur = conn.cursor()
    rows = cur.execute(
        "SELECT id, user_id, action, entity, entity_id, payload_json, prev_hash, record_hash, created_at "
        "FROM audit_log ORDER BY id ASC"
    ).fetchall()
    prev = GENESIS_HASH
    for r in rows:
        rid, uid, action, entity, eid, payload, stored_prev, stored_hash, created_at = r
        if stored_prev != prev:
            return {"valid": False, "checked": rid, "first_bad_id": rid,
                    "reason": "prev_hash не совпадает с предыдущим record_hash"}
        expected = compute_record_hash(prev, uid, action, entity, eid, payload, created_at)
        if stored_hash != expected:
            return {"valid": False, "checked": rid, "first_bad_id": rid,
                    "reason": "record_hash не соответствует содержимому записи"}
        prev = stored_hash
    return {"valid": True, "checked": len(rows), "first_bad_id": None, "reason": "OK"}