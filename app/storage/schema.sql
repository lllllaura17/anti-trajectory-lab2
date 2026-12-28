PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    login TEXT NOT NULL UNIQUE,
    role TEXT NOT NULL CHECK(role IN ('student','teacher','admin')),
    password_hash TEXT NOT NULL,
    email_encrypted BLOB,
    totp_secret_encrypted BLOB,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0,1)),
    key_version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
    focus REAL NOT NULL CHECK(focus >= 0 AND focus <= 1),
    memory REAL NOT NULL CHECK(memory >= 0 AND memory <= 1),
    reflection REAL NOT NULL CHECK(reflection >= 0 AND reflection <= 1),
    risk REAL NOT NULL CHECK(risk >= 0 AND risk <= 1),
    persistence REAL NOT NULL CHECK(persistence >= 0 AND persistence <= 1),
    tag TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS method_docs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    filename TEXT NOT NULL,
    sha256 TEXT NOT NULL UNIQUE,
    doc_type TEXT NOT NULL CHECK(doc_type IN ('lecture','doop','kug','template')),
    uploaded_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS method_chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id INTEGER NOT NULL REFERENCES method_docs(id) ON DELETE CASCADE,
    chunk_index INTEGER NOT NULL,
    chunk_mode TEXT NOT NULL CHECK(chunk_mode IN ('adaptive','fixed')),
    chunk_text TEXT NOT NULL,
    embedding_dim INTEGER NOT NULL,
    embedding_blob BLOB NOT NULL,
    embedding_codec TEXT NOT NULL DEFAULT 'float32_zlib',
    UNIQUE(doc_id, chunk_index, chunk_mode)
);

CREATE TABLE IF NOT EXISTS error_patterns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    defect_type TEXT NOT NULL,
    difficulty TEXT NOT NULL CHECK(difficulty IN ('easy','medium','hard')),
    misconception TEXT NOT NULL,
    template_code TEXT NOT NULL,
    suitable_tags TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pattern_code TEXT NOT NULL REFERENCES error_patterns(code) ON DELETE RESTRICT,
    profile_tag TEXT NOT NULL,
    draft_text TEXT NOT NULL,
    source_chunk_id INTEGER REFERENCES method_chunks(id) ON DELETE SET NULL,
    status TEXT NOT NULL CHECK(status IN ('draft','accepted','rejected')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS submissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    student_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    code_text TEXT NOT NULL,
    auto_passed INTEGER NOT NULL CHECK(auto_passed IN (0,1)),
    score REAL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    submission_id INTEGER NOT NULL REFERENCES submissions(id) ON DELETE CASCADE,
    criticality TEXT NOT NULL CHECK(criticality IN ('Critical','Major','Minor','Suggestion')),
    comment_encrypted BLOB,
    source TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS verifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    reviewer_id INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    decision TEXT NOT NULL CHECK(decision IN ('accepted','rejected','edited')),
    comment_encrypted BLOB,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS telemetry_blocks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    block_idx INTEGER NOT NULL,
    t_start REAL NOT NULL,
    mean_volts REAL NOT NULL,
    rms_volts REAL NOT NULL,
    flags INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS secrets_vault (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    value_encrypted BLOB NOT NULL,
    key_version INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    action TEXT NOT NULL,
    entity TEXT NOT NULL,
    entity_id INTEGER,
    payload_json TEXT,
    prev_hash TEXT NOT NULL,
    record_hash TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Индексы под ключевые запросы
CREATE INDEX IF NOT EXISTS idx_chunks_doc ON method_chunks(doc_id);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status, created_at);
CREATE INDEX IF NOT EXISTS idx_tasks_pattern ON tasks(pattern_code);
CREATE INDEX IF NOT EXISTS idx_sub_student ON submissions(student_id, created_at);
CREATE INDEX IF NOT EXISTS idx_sub_task ON submissions(task_id);
CREATE INDEX IF NOT EXISTS idx_reviews_sub ON reviews(submission_id);
CREATE INDEX IF NOT EXISTS idx_verif_task ON verifications(task_id);
CREATE INDEX IF NOT EXISTS idx_telemetry_t ON telemetry_blocks(t_start);
CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_log(created_at);
CREATE INDEX IF NOT EXISTS idx_audit_entity ON audit_log(entity, entity_id);