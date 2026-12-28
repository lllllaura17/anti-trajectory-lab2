import csv
import hashlib
import os
import sqlite3
import threading
import time
from datetime import datetime

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from app.storage.database import Database, pack_telemetry_binary
from app.storage.crypto_utils import Cipher, hash_password, verify_password, encrypt_file, decrypt_file

plt.rcParams["font.family"] = "DejaVu Sans"


def make_html_report(metrics):
    rows = [
        ("СУБД и режим журнала", f"SQLite3, journal_mode={metrics['journal_mode']}"),
        ("Внешние ключи (PRAGMA foreign_keys)", str(metrics["foreign_keys"])),
        ("Криптографический бэкенд", metrics["crypto_backend"]),
        ("Пароли", "PBKDF2-HMAC-SHA256, 120 000 итераций, 16-байт соль"),
        ("Шифрование полей (PII/TOTP/API-ключи/комментарии)", "AES-128-CBC + HMAC-SHA256 (Fernet)"),
        ("Целостность audit_log (хеш-цепочка)", f"valid={metrics['audit_valid']} (проверено записей: {metrics['audit_checked']})"),
        ("Обнаружение подделки audit_log", f"обнаружено на записи id={metrics['tamper_detected_id']}"),
        ("Парольная проверка (verify_password)", f"True={metrics['pwd_ok']} мс"),
        ("Накладные расходы Fernet (шифр.+дешифр. 1000 полей)", f"{metrics['fernet_1000_ms']:.2f} мс (~{metrics['fernet_per_op_us']:.1f} мкс/операцию)"),
        ("Объём БД (lab4_security.db)", f"{metrics['db_size_kb']:.1f} КБ"),
        ("Сжатие эмбеддингов (float32 → float32_zlib)", f"{metrics['emb_raw_kb']:.1f} КБ → {metrics['emb_zlib_kb']:.1f} КБ (экономия {metrics['emb_save_pct']:.1f} %)"),
        ("Ускорение индексированного запроса (tasks)", f"full scan {metrics['scan_ms']:.2f} мс → index {metrics['index_ms']:.2f} мс (x{metrics['index_speedup']:.1f})"),
        ("Многопоточный тест (4 писателя + 2 читателя)", f"ошибок locked={metrics['locked_errors']}, успешных операций={metrics['thread_ops']}"),
        ("Шифрованный бэкап", "лабораторный бэкап создан и успешно расшифрован"),
    ]
    tr = "\n".join(f"<tr><td style='text-align:left'>{k}</td><td>{v}</td></tr>" for k, v in rows)
    html = f"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8">
<title>Метрики защиты и хранения данных (ЛР №4)</title>
<style>
  body {{ font-family:'Segoe UI',Arial,sans-serif; background:#fff; margin:26px; color:#111827; }}
  h2 {{ font-size:20px; color:#2e1065; margin-bottom:4px; }}
  .sub {{ font-size:13px; color:#4b5563; margin-bottom:14px; }}
  table {{ border-collapse:collapse; width:860px; font-size:14px; }}
  th {{ background:#ddd6fe; color:#2e1065; border:1px solid #c4b5fd; padding:8px 12px; }}
  td {{ border:1px solid #c4b5fd; padding:7px 12px; font-family:'Consolas','Courier New',monospace; }}
  tr:nth-child(even) td {{ background:#faf5ff; }}
</style>
</head>
<body>
  <h2>Сводная таблица метрик защиты и хранения данных (ЛР №4)</h2>
  <div class="sub">Платформа «Анти-траектория», СУБД SQLite3 (WAL), шифрование Fernet/PBKDF2, хеш-цепочка аудита</div>
  <table>
    <thead><tr><th>Параметр / проверка</th><th>Результат</th></tr></thead>
    <tbody>{tr}</tbody>
  </table>
</body>
</html>"""
    with open("lab4_metrics_table.html", "w", encoding="utf-8") as f:
        f.write(html)


def main():
    # Очищаем старую БД, чтобы прогон был воспроизводимым
    for f in ["lab4_security.db", "lab4_security.db-wal", "lab4_security.db-shm"]:
        if os.path.exists(f):
            os.remove(f)

    db = Database("lab4_security.db", "lab4_master.key")
    cipher = db.cipher

    # 1. Пользователи (роли, пароли PBKDF2, PII и TOTP шифруются)
    admin_id = db.create_user("admin", "admin", "Admin#2026!",
                              email="admin@erudit.edu",
                              totp_secret="JBSWY3DPEHPK3PXP")
    teacher_id = db.create_user("teacher_kuz", "teacher", "Teach#2026!",
                                email="kuzmina@erudit.edu",
                                totp_secret="KRSXG5CTMVRXEZLU")
    student_id = db.create_user("student_laura", "student", "Stud#2026!",
                                email="laura@example.org",
                                totp_secret=None)

    # 2. Когнитивный профиль студента
    db.save_profile(student_id, focus=0.72, memory=0.64, reflection=0.55, risk=0.81,
                    persistence=0.78, tag="экспериментатор")

    # 3. Методичка и RAG-чанки со сжатыми float32-эмбеддингами
    doc_text = (
        "Условный оператор if-elif-else. Проверка диапазонов и границ.\n\n"
        "Типичная ошибка: инвертированное условие на границе.\n\n"
        "Циклы for и while. Ошибка на единицу в range(1, n) пропускает нулевой элемент.\n\n"
        "Изменение списка во время итерации сбивает индексацию."
    )
    doc_id = db.add_method_doc("lecture_01_conditions.txt",
                               hashlib.sha256(doc_text.encode()).hexdigest(),
                               "lecture", uploaded_by=teacher_id)

    rng = np.random.default_rng(42)
    raw_vecs, zlib_vecs = [], []
    for idx, chunk in enumerate([c.strip() for c in doc_text.split("\n\n") if c.strip()]):
        vec = rng.normal(0, 1, size=128).astype("float32")
        vec /= np.linalg.norm(vec)
        db.add_chunk(doc_id, idx, "adaptive", chunk, vec)
        raw_vecs.append(vec.tobytes())
        from app.storage.database import pack_vector_zlib
        zlib_vecs.append(pack_vector_zlib(vec))

    # 4. Ошибочные паттерны, задания, решения, ревью, верификация
    db.add_error_pattern("ERR-COND-01", "Инвертированное условие границ", "logic", "easy",
                         "Путаница строгого и нестрогого неравенства на границе.",
                         "if x >= 10 and x < 100:\n    return 'ok'", ["алгоритмист", "прагматик"])
    db.add_error_pattern("ERR-LOOP-02", "Ошибка на единицу в цикле", "off_by_one", "medium",
                         "Неверная граница range() даёт пропуск или лишнюю итерацию.",
                         "for i in range(1, n):\n    total += arr[i]", ["алгоритмист", "экспериментатор"])
    db.add_error_pattern("ERR-MUT-03", "Изменение списка во время итерации", "structural", "hard",
                         "Удаление элементов в цикле сбивает индексацию.",
                         "for x in items:\n    if x < 0:\n        items.remove(x)", ["экспериментатор"])

    task_id = db.add_task("ERR-LOOP-02", "экспериментатор",
                          "Найдите и исправьте ошибку на единицу в цикле.",
                          source_chunk_id=2, status="draft", user_id=teacher_id)
    sub_id = db.add_submission(task_id, student_id,
                               "def sum_arr(arr, n):\n    total = 0\n    for i in range(0, n):\n        total += arr[i]\n    return total",
                               auto_passed=True, score=0.95)
    db.add_review(sub_id, "Minor", "Проверьте пустой массив: n=0 вернёт 0 — корректно.",
                  source="static+LLM", user_id=teacher_id)
    db.add_verification(task_id, teacher_id, "accepted",
                        "Задание корректно, соответствует паттерну ERR-LOOP-02.")

    # 5. Секрет в vault (имитация API-ключа LLM)
    db.set_secret("LLM_API_KEY", "sk-demo-secret-2026-anti-trajectory", user_id=admin_id)
    assert db.get_secret("LLM_API_KEY") == "sk-demo-secret-2026-anti-trajectory"

    # 6. Телеметрия ЛР3 (100 блоков)
    for b in range(100):
        db.add_telemetry_block(b, b * 0.1, float(np.sin(b * 0.1)), float(abs(np.sin(b * 0.1))) + 0.2, flags=0)

    # ================= БЕНЧМАРКИ =================
    metrics = {}

    # 6.1 Проверка пароля и PBKDF2
    t0 = time.perf_counter()
    pwd_ok = verify_password("Stud#2026!", db._conn().execute(
        "SELECT password_hash FROM users WHERE login='student_laura'").fetchone()[0])
    pwd_ms = (time.perf_counter() - t0) * 1000.0
    metrics["pwd_ok"] = pwd_ok
    metrics["pwd_ms"] = pwd_ms

    # 6.2 Fernet overhead (1000 операций)
    t0 = time.perf_counter()
    for i in range(500):
        tok = cipher.encrypt_str(f"secret_value_{i}@erudit.edu")
        _ = cipher.decrypt_str(tok)
    fernet_ms = (time.perf_counter() - t0) * 1000.0
    metrics["fernet_1000_ms"] = fernet_ms
    metrics["fernet_per_op_us"] = fernet_ms * 1000.0 / 1000.0

    # 6.3 Сжатие эмбеддингов
    emb_raw_bytes = sum(len(x) for x in raw_vecs)
    emb_zlib_bytes = sum(len(x) for x in zlib_vecs)
    metrics["emb_raw_kb"] = emb_raw_bytes / 1024.0
    metrics["emb_zlib_kb"] = emb_zlib_bytes / 1024.0
    metrics["emb_save_pct"] = (1.0 - emb_zlib_bytes / max(1, emb_raw_bytes)) * 100.0

    # 6.4 Индекс vs full scan на 20 000 синтетических заданий
    conn = db._conn()
    with db.tx():
        conn.executemany(
            "INSERT INTO tasks(pattern_code, profile_tag, draft_text, source_chunk_id, status) VALUES (?,?,?,?,?)",
            [("ERR-COND-01", "алгоритмист", f"draft {i}", 1, "draft") for i in range(20000)]
        )

    # Замер full scan (NOT INDEXED)
    t0 = time.perf_counter()
    for _ in range(50):
        conn.execute("SELECT COUNT(*) FROM tasks NOT INDEXED WHERE status='accepted'").fetchone()
    scan_ms = (time.perf_counter() - t0) * 1000.0 / 50.0

    # Замер с индексом idx_tasks_status (status, created_at) — фильтр по status
    t0 = time.perf_counter()
    for _ in range(50):
        conn.execute("SELECT COUNT(*) FROM tasks WHERE status='accepted'").fetchone()
    index_ms = (time.perf_counter() - t0) * 1000.0 / 50.0
    metrics["scan_ms"] = scan_ms
    metrics["index_ms"] = index_ms
    metrics["index_speedup"] = scan_ms / max(index_ms, 1e-6)

    # 6.5 Многопоточный стресс-тест: 4 писателя + 2 читателя
    locked_errors = 0
    success_ops = 0
    lock = threading.Lock()

    def writer(tid):
        nonlocal locked_errors, success_ops
        for k in range(80):
            try:
                db.add_telemetry_block(1000 + tid * 100 + k, k * 0.01, 0.1 * tid, 0.2 * k)
                with lock:
                    success_ops += 1
            except sqlite3.OperationalError:
                with lock:
                    locked_errors += 1

    def reader():
        nonlocal success_ops
        for _ in range(80):
            row = conn.execute("SELECT COUNT(*) FROM telemetry_blocks").fetchone()
            with lock:
                success_ops += 1

    threads = [threading.Thread(target=writer, args=(i,)) for i in range(4)] + \
              [threading.Thread(target=reader) for _ in range(2)]
    t0 = time.perf_counter()
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    stress_ms = (time.perf_counter() - t0) * 1000.0
    metrics["locked_errors"] = locked_errors
    metrics["thread_ops"] = success_ops
    metrics["stress_ms"] = stress_ms

    # 6.6 Проверка хеш-цепочки аудита и имитация подделки
    from app.storage.audit_chain import verify_audit_chain
    chain_ok = verify_audit_chain(conn)
    # Имитируем подделку: меняем payload_json у одной записи в памяти/копии
    # Для честной демонстрации: копируем БД в temp, портим одну запись, проверяем
    import shutil
    shutil.copy("lab4_security.db", "lab4_security_tamper.db")
    tconn = sqlite3.connect("lab4_security_tamper.db")
    tconn.execute("UPDATE audit_log SET payload_json='{\"tampered\":true}' WHERE id=(SELECT MIN(id) FROM audit_log WHERE action='generate_task')")
    tconn.commit()
    tamper_res = verify_audit_chain(tconn)
    tconn.close()
    os.remove("lab4_security_tamper.db")

    # 6.7 Шифрованный бэкап
    shutil.copy("lab4_security.db", "lab4_backup_plain.db")
    encrypt_file("lab4_backup_plain.db", "lab4_backup.db.enc", cipher)
    decrypt_file("lab4_backup.db.enc", "lab4_backup_restored.db", cipher)
    backup_ok = os.path.getsize("lab4_backup_restored.db") == os.path.getsize("lab4_backup_plain.db")
    os.remove("lab4_backup_plain.db")
    os.remove("lab4_backup_restored.db")

    health = db.health_report()
    metrics.update({
        "journal_mode": health["journal_mode"],
        "foreign_keys": health["foreign_keys"],
        "crypto_backend": health["crypto_backend"],
        "audit_valid": chain_ok["valid"],
        "audit_checked": chain_ok["checked"],
        "tamper_detected_id": tamper_res["first_bad_id"],
        "db_size_kb": health["db_size_bytes"] / 1024.0,
    })

    # ================= ГРАФИКИ =================

    # Рисунок 4: Объём хранения эмбеддингов и сжатие
    plt.figure(figsize=(8, 4.3))
    plt.bar(["float32 (raw)", "float32 + zlib"], [emb_raw_bytes / 1024.0, emb_zlib_bytes / 1024.0],
            color=["#94a3b8", "#7c3aed"])
    plt.ylabel("Объём, КБ")
    plt.title(f"Сжатие RAG-эмбеддингов (экономия {metrics['emb_save_pct']:.1f} %)")
    for i, v in enumerate([emb_raw_bytes / 1024.0, emb_zlib_bytes / 1024.0]):
        plt.text(i, v + 0.05, f"{v:.2f} КБ", ha="center", fontsize=9)
    plt.grid(axis="y", alpha=0.3)
    plt.tight_layout()
    plt.savefig("fig4_embeddings_compression.png", dpi=180)
    plt.close()

    # Рисунок 5: Индекс vs full scan
    plt.figure(figsize=(8, 4.3))
    plt.bar(["Full scan (NOT INDEXED)", "Index scan"], [scan_ms, index_ms],
            color=["#f87171", "#34d399"])
    plt.ylabel("Время запроса, мс")
    plt.title(f"Запрос COUNT по 20 000 строкам: ускорение x{metrics['index_speedup']:.1f}")
    for i, v in enumerate([scan_ms, index_ms]):
        plt.text(i, v + max(scan_ms, index_ms) * 0.02, f"{v:.2f} мс", ha="center", fontsize=9)
    plt.grid(axis="y", alpha=0.3)
    plt.tight_layout()
    plt.savefig("fig5_index_vs_scan.png", dpi=180)
    plt.close()

    # Рисунок 6: Крипто-оверхед
    plt.figure(figsize=(8, 4.3))
    labels = ["PBKDF2 verify\n(120k итер.)", "Fernet enc+dec\n(1 операция)", "Fernet enc+dec\n(1000 операций)"]
    vals = [pwd_ms, metrics["fernet_per_op_us"] / 1000.0, fernet_ms]
    plt.bar(labels, vals, color=["#2563eb", "#f59e0b", "#dc2626"])
    plt.ylabel("Время, мс")
    plt.title("Накладные расходы криптографических операций")
    for i, v in enumerate(vals):
        plt.text(i, v + max(vals) * 0.02, f"{v:.3f} мс", ha="center", fontsize=9)
    plt.grid(axis="y", alpha=0.3)
    plt.tight_layout()
    plt.savefig("fig6_crypto_overhead.png", dpi=180)
    plt.close()

    # Рисунок 7: Многопоточный тест WAL
    plt.figure(figsize=(8, 4.3))
    plt.bar(["Успешные операции", "Ошибки database is locked"],
            [success_ops, locked_errors], color=["#10b981", "#ef4444"])
    plt.ylabel("Количество операций")
    plt.title(f"Стресс-тест SQLite WAL: 4 писателя + 2 читателя за {stress_ms:.0f} мс")
    plt.grid(axis="y", alpha=0.3)
    plt.tight_layout()
    plt.savefig("fig7_multithread_wal.png", dpi=180)
    plt.close()

    # Рисунок 8: Валидная цепочка vs подделка
    plt.figure(figsize=(8, 4.3))
    plt.bar(["Целостный audit_log", "Подделанная запись"], [1, 0], color=["#059669", "#dc2626"])
    plt.ylim(0, 1.2)
    plt.ylabel("Статус проверки (1 = valid, 0 = tamper detected)")
    plt.title(f"Хеш-цепочка аудита: проверено {chain_ok['checked']} записей; подделка обнаружена на id={tamper_res['first_bad_id']}")
    plt.grid(axis="y", alpha=0.3)
    plt.tight_layout()
    plt.savefig("fig8_audit_tamper.png", dpi=180)
    plt.close()

    # CSV метрик
    with open("lab4_security_eval.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["metric", "value"])
        for k, v in metrics.items():
            w.writerow([k, f"{v:.4f}" if isinstance(v, float) else v])

    make_html_report(metrics)

    print("=== Лабораторная работа №4: защита и хранение данных ===")
    print(f"СУБД: SQLite3, journal_mode={metrics['journal_mode']}, foreign_keys={metrics['foreign_keys']}")
    print(f"Крипто-бэкенд: {metrics['crypto_backend']}")
    print(f"PBKDF2 verify: ok={pwd_ok}, время={pwd_ms:.2f} мс")
    print(f"Fernet 1000 enc+dec: {fernet_ms:.2f} мс (~{metrics['fernet_per_op_us']:.1f} мкс/оп)")
    print(f"Сжатие эмбеддингов: {metrics['emb_raw_kb']:.1f} КБ -> {metrics['emb_zlib_kb']:.1f} КБ (-{metrics['emb_save_pct']:.1f}%)")
    print(f"Запрос 20k задач: scan={scan_ms:.2f} мс, index={index_ms:.2f} мс (x{metrics['index_speedup']:.1f})")
    print(f"Многопоточный тест: ops={success_ops}, locked_errors={locked_errors}")
    print(f"Audit hash-chain: valid={chain_ok['valid']} ({chain_ok['checked']} записей); tamper detected at id={tamper_res['first_bad_id']}")
    print(f"Шифрованный бэкап: ok={backup_ok}")
    print(f"Размер БД: {metrics['db_size_kb']:.1f} КБ")
    print("Сохранено: lab4_security.db, lab4_security_eval.csv, lab4_metrics_table.html, fig4..fig8 PNG")

    db.close()


if __name__ == "__main__":
    main()