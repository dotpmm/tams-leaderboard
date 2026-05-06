CREATE TABLE IF NOT EXISTS scores (
    id       SERIAL PRIMARY KEY,
    username VARCHAR(100) NOT NULL,
    event_id INTEGER      NOT NULL,
    score    INTEGER      NOT NULL DEFAULT 0,
    CONSTRAINT uq_user_event UNIQUE (username, event_id)
);

CREATE INDEX IF NOT EXISTS idx_scores_event_score ON scores (event_id, score DESC);