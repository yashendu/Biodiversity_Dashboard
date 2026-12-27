"""Database connections, schema migration, and least-privilege roles."""
from __future__ import annotations

import logging
import os
import sqlite3
from pathlib import Path

from .config import CONFIG, ROOT, db_backend

log = logging.getLogger(__name__)


def _db_settings(cfg: dict | None = None) -> dict:
    c = cfg or CONFIG
    return c["db"]


class PgConnection:
    """Thin DB-API adapter so both SQLite and psycopg2 share `conn.execute(...)`."""

    def __init__(self, raw):
        self._raw = raw

    def execute(self, sql, params=None):
        cur = self._raw.cursor()
        cur.execute(sql, params)
        return cur

    def cursor(self):
        return self._raw.cursor()

    def commit(self):
        return self._raw.commit()

    def rollback(self):
        return self._raw.rollback()

    def close(self):
        return self._raw.close()

    @property
    def autocommit(self):
        return self._raw.autocommit

    @autocommit.setter
    def autocommit(self, value):
        self._raw.autocommit = value


def connect(cfg: dict | None = None, role: str = "etl"):
    """Open a connection. `role='reader'` uses the reporting-only DB role."""
    c = cfg or CONFIG
    if db_backend(c) == "sqlite":
        path = ROOT / c["data"]["database_path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(path), timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    import psycopg2
    import psycopg2.extras

    d = _db_settings(c)
    user = d["user"]
    password = os.environ.get(d["password_env"], "biodiv_dev")
    if role == "reader":
        user = os.environ.get("BIODIV_WEB_DB_USER", "biodiv_reader")
    elif role == "reviewer":
        user = os.environ.get("BIODIV_REVIEWER_DB_USER", "biodiv_reviewer")
    conn = psycopg2.connect(
        host=os.environ.get("BIODIV_DB_HOST", d["host"]),
        port=int(os.environ.get("BIODIV_DB_PORT", d["port"])),
        dbname=os.environ.get("BIODIV_DB_NAME", d["name"]),
        user=user,
        password=password,
        connect_timeout=d.get("connect_timeout", 10),
    )
    conn.autocommit = False
    return PgConnection(conn)


def row_as_dict(cur, row):
    if row is None:
        return None
    if hasattr(row, "keys"):
        return dict(row)
    cols = [d[0] for d in cur.description]
    return dict(zip(cols, row))


def rows_as_dicts(cur):
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def _placeholders(cfg: dict | None = None) -> dict:
    if db_backend(cfg) == "postgresql":
        return {
            "q": "quality.", "r": "reporting.", "a": "audit.",
            "serial": "SERIAL", "json": "JSONB", "ts": "TIMESTAMPTZ",
            "bool": "BOOLEAN", "bool_true": "TRUE", "bool_false": "FALSE",
            "audit_trigger": """
CREATE OR REPLACE FUNCTION audit.prevent_audit_mutation() RETURNS TRIGGER AS $$
BEGIN
    RAISE EXCEPTION 'audit_event is append-only';
END; $$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS trg_audit_event_append_only ON audit.audit_event;
CREATE TRIGGER trg_audit_event_append_only
    BEFORE UPDATE OR DELETE ON audit.audit_event
    FOR EACH ROW EXECUTE FUNCTION audit.prevent_audit_mutation();
""",
        }
    return {
        "q": "quality_", "r": "report_", "a": "audit_",
        "serial": "INTEGER", "json": "TEXT", "ts": "TEXT",
        "bool": "INTEGER", "bool_true": "1", "bool_false": "0", "audit_trigger": "",
    }


def init_db(conn, cfg: dict | None = None):
    """Apply every numbered migration in order (idempotent, CREATE IF NOT EXISTS)."""
    if db_backend(cfg) != "sqlite":
        cur = conn.cursor()
        for schema in ("quality", "reporting", "audit"):
            cur.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
        cur.close()
    ph = _placeholders(cfg)
    for path in sorted((ROOT / "migrations").glob("*.sql")):
        sql = path.read_text(encoding="utf-8").format(**ph)
        if db_backend(cfg) == "sqlite":
            conn.executescript(sql)
        else:
            cur = conn.cursor()
            cur.execute(sql)
            cur.close()
    conn.commit()


def ensure_roles(conn, cfg: dict | None = None):
    """Create least-privilege roles for PostgreSQL (idempotent, superuser needed)."""
    if db_backend(cfg) != "postgresql":
        return
    d = _db_settings(cfg)
    pwd = os.environ.get(d["password_env"], "biodiv_dev")
    reader = os.environ.get("BIODIV_WEB_DB_USER", "biodiv_reader")
    reviewer = os.environ.get("BIODIV_REVIEWER_DB_USER", "biodiv_reviewer")
    writer = d["user"]
    safe_pwd = pwd.replace("'", "''")
    safe_reader = reader.replace("'", "''")
    safe_reviewer = reviewer.replace("'", "''")
    safe_writer = writer.replace("'", "''")
    conn.autocommit = True
    cur = conn.cursor()
    try:
        cur.execute(f"""
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{safe_reader}') THEN
        CREATE ROLE {safe_reader} LOGIN PASSWORD '{safe_pwd}';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{safe_reviewer}') THEN
        CREATE ROLE {safe_reviewer} LOGIN PASSWORD '{safe_pwd}';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{safe_writer}') THEN
        CREATE ROLE {safe_writer} LOGIN PASSWORD '{safe_pwd}';
    END IF;
END $$;
""")
        cur.execute("GRANT USAGE ON SCHEMA reporting TO " + safe_reader)
        cur.execute("GRANT SELECT ON ALL TABLES IN SCHEMA reporting TO " + safe_reader)
        cur.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA reporting GRANT SELECT ON TABLES TO " + safe_reader)
        cur.execute("REVOKE ALL ON SCHEMA quality, audit FROM " + safe_reader)

        # Reviewer: read quality + reporting, append decisions and audit events, and
        # change only the two explicit review status columns. No reporting writes.
        cur.execute("GRANT USAGE ON SCHEMA quality, reporting, audit TO " + safe_reviewer)
        cur.execute("GRANT SELECT ON ALL TABLES IN SCHEMA quality, reporting TO " + safe_reviewer)
        cur.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA quality, reporting "
                    "GRANT SELECT ON TABLES TO " + safe_reviewer)
        cur.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA quality, audit TO " + safe_reviewer)
        cur.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA quality, audit "
                    "GRANT USAGE, SELECT ON SEQUENCES TO " + safe_reviewer)
        cur.execute("GRANT INSERT ON quality.review_decision TO " + safe_reviewer)
        cur.execute("GRANT UPDATE (resolution_status) ON quality.dq_issue TO " + safe_reviewer)
        cur.execute("GRANT UPDATE (validation_status) ON quality.geo_admin2 TO " + safe_reviewer)
        cur.execute("GRANT INSERT ON audit.audit_event TO " + safe_reviewer)

        cur.execute("GRANT ALL ON SCHEMA quality, reporting, audit TO " + safe_writer)
    except Exception as exc:  # noqa: BLE001
        log.warning("Role setup skipped (insufficient privileges?): %s", exc)
    finally:
        cur.close()
        conn.autocommit = False


def audit(conn, cfg: dict | None = None, *, actor: str, action: str,
          entity_type: str, entity_id: str, correlation_id: str,
          before: dict | None = None, after: dict | None = None, reason: str = ""):
    import json
    import datetime as dt

    ts = dt.datetime.now(dt.timezone.utc).isoformat()
    before_json = json.dumps(before, ensure_ascii=False, default=str)
    after_json = json.dumps(after, ensure_ascii=False, default=str)
    table = _table("a", "audit_event", cfg)
    if db_backend(cfg) == "postgresql":
        import psycopg2.extras

        conn.cursor().execute(
            f"INSERT INTO {table} (occurred_at, actor, action, entity_type, entity_id, "
            "before_json, after_json, correlation_id, reason) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (ts, actor, action, entity_type, entity_id,
             psycopg2.extras.Json(before or {}), psycopg2.extras.Json(after or {}),
             correlation_id, reason),
        )
    else:
        conn.execute(
            f"INSERT INTO {table} (occurred_at, actor, action, entity_type, entity_id, "
            "before_json, after_json, correlation_id, reason) VALUES (?,?,?,?,?,?,?,?,?)",
            (ts, actor, action, entity_type, entity_id,
             before_json, after_json, correlation_id, reason),
        )


def _table(prefix: str, table: str, cfg: dict | None = None) -> str:
    from .config import t
    return t(prefix, table, cfg)
