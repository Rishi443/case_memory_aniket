CREATE TABLE facts (
  fact_id     TEXT PRIMARY KEY,
  case_id     TEXT NOT NULL,
  path        TEXT NOT NULL,               -- allowlisted dotted path, e.g. 'loan.amount'
  value       TEXT NOT NULL,               -- JSON
  field_class TEXT NOT NULL CHECK (field_class IN ('hard','link','soft')),
  source      TEXT NOT NULL CHECK (source IN ('ledger','los','chat','tool','fixture')),
  authority   INTEGER NOT NULL,            -- ledger=3, los/tool=2, chat=1, fixture=source it mimics
  source_ref  TEXT NOT NULL,               -- event_id | action_id | turn_id | doc_id
  written_by  TEXT NOT NULL,               -- adapter/tool identity
  valid_from  TEXT NOT NULL,
  invalid_at  TEXT,                        -- supersession, never UPDATE of value
  pinned_until TEXT
);
CREATE INDEX idx_facts_live ON facts(case_id, path) WHERE invalid_at IS NULL;

CREATE TABLE fact_audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  fact_id TEXT, case_id TEXT NOT NULL, op TEXT NOT NULL
    CHECK (op IN ('commit','supersede','reject','forget')),
  reason TEXT, before TEXT, after TEXT, actor TEXT NOT NULL, at TEXT NOT NULL
);

CREATE TABLE case_state (
  case_id TEXT NOT NULL, snapshot TEXT NOT NULL,   -- JSON mirror of SoR
  source TEXT NOT NULL, as_of TEXT NOT NULL,
  PRIMARY KEY (case_id, as_of)
);

CREATE TABLE dialog_summaries (
  case_id TEXT NOT NULL, session_id TEXT NOT NULL,
  summary TEXT NOT NULL, turns_through INTEGER NOT NULL, at TEXT NOT NULL,
  PRIMARY KEY (case_id, session_id)
);

CREATE TABLE consumed_events (                      -- ingest idempotency
  source TEXT NOT NULL, event_id TEXT NOT NULL, at TEXT NOT NULL,
  PRIMARY KEY (source, event_id)
);
