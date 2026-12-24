"""Versioned data-quality rule engine and report generator."""
from __future__ import annotations

import datetime as dt
from collections import Counter, defaultdict

from .config import t
from .transforms import clean_text


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def validate_headers(sheet: str, headers: list[str], mapping: dict) -> list[dict]:
    """Check expected_header guards; drift is DQ-015 (error, aborts sheet)."""
    drift = []
    for col, expected in mapping.get("expected_headers", {}).items():
        idx = _col_index(col)
        actual = clean_text(headers[idx - 1] if idx <= len(headers) else None)[0] or ""
        if actual.strip() != expected.strip():
            drift.append({
                "rule": "DQ-015", "field": col, "observed_value": actual,
                "message": f"Header drift in {sheet}!{col}: expected {expected!r}, found {actual!r}",
                "clarification": "CL-008",
            })
    return drift


def _col_index(letters: str) -> int:
    n = 0
    for ch in letters.upper():
        if ch.isalpha():
            n = n * 26 + ord(ch) - 64
        else:
            break
    return n


class DQEngine:
    def __init__(self, conn, cfg: dict, rules_doc: dict):
        self.conn = conn
        self.cfg = cfg
        self.version = rules_doc["version"]
        self.rules = {r["id"]: r for r in rules_doc["rules"]}
        self.issues: list[dict] = []
        self.aborted_sheets: list[str] = []

    def add(self, rule_id: str, *, occurrence_id=None, source_sheet=None,
            source_row=None, field=None, observed_value=None, message="",
            clarification=None) -> bool:
        rule = self.rules.get(rule_id)
        if not rule or not rule.get("active", True):
            return False
        val = clean_text(observed_value)[0] if observed_value is not None else None
        if val is not None and len(val) > 500:
            val = val[:500] + "..."
        self.issues.append({
            "rule_id": rule_id, "severity": rule["severity"],
            "occurrence_id": occurrence_id, "source_sheet": source_sheet,
            "source_row": source_row, "field": field, "observed_value": val,
            "message": message, "clarification_id": clarification,
            "resolution_status": "open", "created_at": utc_now(),
        })
        return True

    def add_issue(self, note: dict, **ctx) -> bool:
        return self.add(note["rule"], field=note.get("field"),
                        observed_value=note.get("value"),
                        message=note.get("message", ""),
                        clarification=note.get("clarification"), **ctx)

    def counts(self) -> dict:
        c = Counter(i["severity"] for i in self.issues)
        return {"error": c["error"], "warning": c["warning"], "info": c["info"],
                "total": len(self.issues)}

    def by_rule(self) -> list[dict]:
        c = Counter((i["rule_id"], i["severity"]) for i in self.issues)
        rules = self.rules
        return [
            {"rule_id": rid, "name": rules[rid]["name"], "severity": sev,
             "count": n, "action": rules[rid]["action"], "description": rules[rid]["description"]}
            for (rid, sev), n in sorted(c.items())
        ]

    def unmapped_columns(self) -> list[dict]:
        c = Counter((i["source_sheet"], i["field"], i["observed_value"]) for i in self.issues
                    if i["rule_id"] == "DQ-011" and i["field"])
        out = defaultdict(lambda: {"sheet": "", "column": "", "header": "", "non_null_count": 0})
        for (sheet, col, header), n in c.items():
            row = out[(sheet, col)]
            row.update({"sheet": sheet, "column": col, "header": header or ""})
            row["non_null_count"] += n
        return sorted(out.values(), key=lambda r: (r["sheet"], r["column"]))

    def persist(self, batch_id: str, rows_checked: int):
        conn = self.conn
        is_pg = self.cfg["db"]["backend"].lower() == "postgresql"
        ph = "%s" if is_pg else "?"
        bt = "TRUE" if is_pg else "1"
        dq_rule = t("q", "dq_rule", self.cfg)
        dq_run = t("q", "dq_run", self.cfg)
        dq_issue = t("q", "dq_issue", self.cfg)

        for rid, rule in self.rules.items():
            existing = conn.execute(f"SELECT 1 FROM {dq_rule} WHERE rule_id = {ph}", (rid,)).fetchone()
            if existing:
                conn.execute(
                    f"UPDATE {dq_rule} SET name={ph}, severity={ph}, action={ph}, "
                    f"description={ph}, version={ph}, active={bt} WHERE rule_id={ph}",
                    (rule["name"], rule["severity"], rule["action"],
                     rule["description"], self.version, rid),
                )
            else:
                conn.execute(
                    f"INSERT INTO {dq_rule} (rule_id, name, severity, action, description, version, active) "
                    f"VALUES ({ph},{ph},{ph},{ph},{ph},{ph},{bt})",
                    (rid, rule["name"], rule["severity"], rule["action"],
                     rule["description"], self.version),
                )
            n = sum(1 for i in self.issues if i["rule_id"] == rid)
            conn.execute(
                f"INSERT INTO {dq_run} (batch_id, rule_id, rows_checked, issues_count, rule_version, executed_at) "
                f"VALUES ({ph},{ph},{ph},{ph},{ph},{ph})",
                (batch_id, rid, rows_checked, n, self.version, utc_now()),
            )
        for i in self.issues:
            conn.execute(
                f"INSERT INTO {dq_issue} (batch_id, run_id, rule_id, occurrence_id, source_sheet, "
                f"source_row, field, observed_value, message, clarification_id, resolution_status, created_at) "
                f"VALUES ({ph},NULL,{ph},{ph},{ph},{ph},{ph},{ph},{ph},{ph},{ph},{ph})",
                (batch_id, i["rule_id"], i["occurrence_id"], i["source_sheet"], i["source_row"],
                 i["field"], i["observed_value"], i["message"], i["clarification_id"],
                 i["resolution_status"], i["created_at"]),
            )
