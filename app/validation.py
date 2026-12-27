"""Human-in-the-loop validation over quality-layer items (no scientific auto-approval).

Reviewers act on DQ issues and draft geographic tuples. Every decision is appended to
quality.review_decision and mirrored to the append-only audit.audit_event with before/after
state. Immutable reporting.* snapshots are never modified by this path.
"""
from __future__ import annotations

import datetime as dt
import secrets

from . import db
from .config import CONFIG, t
from .db import row_as_dict, rows_as_dicts

ENTITY_TYPES = ("dq_issue", "geo_admin2")
DECISIONS = ("confirmed", "rejected", "deferred")
STATUS_COLUMN = {"dq_issue": "resolution_status", "geo_admin2": "validation_status"}
STATUS_VALUE = {
    "confirmed": "moderator_confirmed",
    "rejected": "moderator_rejected",
    "deferred": "moderator_deferred",
}


def _ph(cfg: dict) -> str:
    return "%s" if cfg["db"]["backend"].lower() == "postgresql" else "?"


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def queue(conn, cfg: dict | None = None, *, status: str = "open", rule: str | None = None,
          entity_type: str | None = None, limit: int = 50, offset: int = 0) -> dict:
    c = cfg or CONFIG
    ph = _ph(c)
    limit = max(1, min(int(limit), 200))
    offset = max(0, int(offset))
    items: list[dict] = []
    combined = entity_type in (None, "", "all")
    # For the combined queue, apply limit/offset after merging so total rows == limit.
    q_limit, q_offset = (limit, 0) if combined else (limit, offset)

    if entity_type in (None, "", "all", "dq_issue") and status == "open":
        clauses = ["i.resolution_status = 'open'"]
        params: list = []
        if rule:
            clauses.append(f"i.rule_id = {ph}")
            params.append(rule)
        sql = (
            f"SELECT i.issue_id AS entity_id, 'dq_issue' AS entity_type, i.batch_id, "
            "i.rule_id, r.severity, r.name AS rule_name, i.occurrence_id, "
            "i.source_sheet, i.source_row, i.field, i.observed_value, i.message, "
            "i.clarification_id, i.resolution_status AS status "
            f"FROM {t('q','dq_issue',c)} i "
            f"LEFT JOIN {t('q','dq_rule',c)} r ON r.rule_id = i.rule_id "
            f"WHERE {' AND '.join(clauses)} "
            f"ORDER BY i.issue_id LIMIT {ph} OFFSET {ph}"
        )
        items.extend(rows_as_dicts(conn.execute(sql, params + [q_limit, q_offset])))

    if entity_type in (None, "", "all", "geo_admin2") and status == "open":
        sql = (
            f"SELECT g.admin2_id AS entity_id, 'geo_admin2' AS entity_type, "
            "co.name AS country, a1.name AS admin1, g.name, g.confidence, "
            "g.clarification_ids, g.validation_status AS status "
            f"FROM {t('q','geo_admin2',c)} g "
            f"JOIN {t('q','geo_admin1',c)} a1 ON a1.admin1_id = g.admin1_id "
            f"JOIN {t('q','geo_country',c)} co ON co.country_id = a1.country_id "
            "WHERE g.validation_status IS NULL OR g.validation_status NOT LIKE "
            f"{ph} ORDER BY g.admin2_id LIMIT {ph} OFFSET {ph}"
        )
        for row in rows_as_dicts(conn.execute(sql, ["%validated%", q_limit, q_offset])):
            row["message"] = "Draft geographic tuple pending scientist validation"
            items.append(row)

    items.sort(key=lambda r: (r["entity_type"], r["entity_id"]))
    if combined:
        items = items[offset:offset + limit]
    return {"status": status, "rule": rule, "items": items, "count": len(items),
            "limit": limit, "offset": offset}


def summary(conn, cfg: dict | None = None) -> dict:
    c = cfg or CONFIG
    ph = _ph(c)
    q_issue = t("q", "dq_issue", c)
    q_geo = t("q", "geo_admin2", c)
    q_dec = t("q", "review_decision", c)

    def count(sql, params=()):
        return conn.execute(sql, params).fetchone()[0]

    by_decision = rows_as_dicts(conn.execute(
        f"SELECT decision, COUNT(*) AS count FROM {q_dec} GROUP BY decision ORDER BY decision"))
    recent = rows_as_dicts(conn.execute(
        f"SELECT * FROM {q_dec} ORDER BY decided_at DESC, decision_id DESC LIMIT 12"))
    return {
        "open_dq_issues": count(f"SELECT COUNT(*) FROM {q_issue} WHERE resolution_status = 'open'"),
        "resolved_dq_issues": count(f"SELECT COUNT(*) FROM {q_issue} WHERE resolution_status <> 'open'"),
        "draft_geo_admin2": count(
            f"SELECT COUNT(*) FROM {q_geo} WHERE validation_status IS NULL "
            f"OR validation_status NOT LIKE {ph}", ["%validated%"]),
        "decisions_total": count(f"SELECT COUNT(*) FROM {q_dec}"),
        "by_decision": by_decision,
        "recent_decisions": recent,
    }


def _fetch_entity(conn, cfg: dict, entity_type: str, entity_id: int):
    ph = _ph(cfg)
    if entity_type == "dq_issue":
        cur = conn.execute(
            f"SELECT issue_id, batch_id, rule_id, resolution_status AS status, message "
            f"FROM {t('q','dq_issue',cfg)} WHERE issue_id = {ph}", (entity_id,))
        return row_as_dict(cur, cur.fetchone())
    cur = conn.execute(
        f"SELECT admin2_id, name, validation_status AS status "
        f"FROM {t('q','geo_admin2',cfg)} WHERE admin2_id = {ph}", (entity_id,))
    return row_as_dict(cur, cur.fetchone())


def record_decision(conn, cfg: dict | None = None, *, actor: str, role: str,
                    entity_type: str, entity_id, decision: str, note: str,
                    correlation_id: str | None = None) -> dict:
    """Append one reviewer decision, update only the review status column, and audit it."""
    c = cfg or CONFIG
    if entity_type not in ENTITY_TYPES:
        raise ValueError("entity_type must be dq_issue or geo_admin2")
    if decision not in DECISIONS:
        raise ValueError("decision must be confirmed, rejected or deferred")
    try:
        eid = int(entity_id)
    except (TypeError, ValueError) as exc:
        raise ValueError("entity_id must be an integer") from exc
    note = (note or "").strip()
    if len(note) < 3 or len(note) > 2000:
        raise ValueError("note is required (3-2000 characters)")
    before = _fetch_entity(conn, c, entity_type, eid)
    if before is None:
        raise LookupError(f"{entity_type} {eid} not found")

    ph = _ph(c)
    now = _now()
    corr = correlation_id or secrets.token_hex(12)
    new_status = STATUS_VALUE[decision]
    after = dict(before, status=new_status)
    decision_row = {
        "entity_type": entity_type, "entity_id": eid,
        "batch_id": before.get("batch_id"), "decision": decision,
        "note": note, "reviewer": actor, "role": role,
        "correlation_id": corr, "decided_at": now,
    }
    cols = list(decision_row)
    conn.execute(
        f"INSERT INTO {t('q','review_decision',c)} ({','.join(cols)}) "
        f"VALUES ({','.join([ph] * len(cols))})",
        [decision_row[k] for k in cols],
    )
    conn.execute(
        f"UPDATE {t('q', entity_type, c)} SET {STATUS_COLUMN[entity_type]} = {ph} "
        f"WHERE {('issue_id' if entity_type == 'dq_issue' else 'admin2_id')} = {ph}",
        (new_status, eid),
    )
    db.audit(conn, c, actor=actor, action="HITL_REVIEW_DECISION",
             entity_type=entity_type, entity_id=str(eid),
             before=before, after=after, correlation_id=corr, reason=note)
    conn.commit()
    return {"decision": decision_row, "before": before, "after": after}
