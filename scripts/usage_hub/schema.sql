-- One row per model call (Claude message, Codex step, delegated run). Counts only: no prompt, no path, no repository.
CREATE TABLE IF NOT EXISTS usage (
  uid TEXT PRIMARY KEY,
  seq INTEGER NOT NULL,          -- arrival order; readers page on it
  machine TEXT NOT NULL,         -- first machine that sent the row
  kind TEXT NOT NULL,            -- local | cloud | ci
  ts TEXT NOT NULL,
  backend TEXT NOT NULL,
  model TEXT,
  input_tokens INTEGER NOT NULL DEFAULT 0,   -- fresh input, never cache reads
  output_tokens INTEGER NOT NULL DEFAULT 0,
  cache_read INTEGER NOT NULL DEFAULT 0,
  cache_write INTEGER NOT NULL DEFAULT 0,
  reasoning INTEGER NOT NULL DEFAULT 0
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS usage_seq ON usage(seq);
