CREATE TABLE IF NOT EXISTS scores (
    id       SERIAL PRIMARY KEY,
    username VARCHAR(100) NOT NULL,
    event_id INTEGER      NOT NULL,
    score    INTEGER      NOT NULL DEFAULT 0,
    CONSTRAINT uq_user_event UNIQUE (username, event_id)
);

CREATE INDEX IF NOT EXISTS idx_scores_event_score ON scores (event_id, score DESC);

CREATE TABLE IF NOT EXISTS users (
    id            SERIAL PRIMARY KEY,
    username      VARCHAR(100) UNIQUE NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    role          VARCHAR(20) NOT NULL,
    event_id      INTEGER,
    active        BOOLEAN NOT NULL DEFAULT TRUE,
    created_at    TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS gridboards (
    id             INTEGER PRIMARY KEY,
    current_mode   VARCHAR(30) NOT NULL DEFAULT 'multi_event',
    current_config JSONB NOT NULL DEFAULT '{}'::jsonb,
    last_seen      TIMESTAMP
);
