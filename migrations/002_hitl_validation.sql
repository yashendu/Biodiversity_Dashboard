-- Phase 2 HITL validation: append-only reviewer decisions over quality-layer items.
-- Never modifies immutable reporting.* snapshots and never auto-approves scientific content.

CREATE TABLE IF NOT EXISTS {q}review_decision (
    decision_id         {serial} PRIMARY KEY,
    entity_type         TEXT NOT NULL CHECK (entity_type IN ('dq_issue', 'geo_admin2')),
    entity_id           INTEGER NOT NULL,
    batch_id            TEXT,
    decision            TEXT NOT NULL CHECK (decision IN ('confirmed', 'rejected', 'deferred')),
    note                TEXT NOT NULL,
    reviewer            TEXT NOT NULL,
    role                TEXT NOT NULL,
    correlation_id      TEXT NOT NULL,
    decided_at          {ts} NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_review_decision_entity
    ON {q}review_decision(entity_type, entity_id, decided_at DESC);
