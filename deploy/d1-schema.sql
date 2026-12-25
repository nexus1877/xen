CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    task TEXT,
    mode TEXT,
    models TEXT,
    status TEXT,
    duration REAL,
    turns INTEGER,
    tokens_in INTEGER,
    tokens_out INTEGER,
    degraded INTEGER,
    open_issues INTEGER,
    record TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS runs_created_at ON runs (created_at);
