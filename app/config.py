"""Configuration loader and backend-aware table naming."""
from __future__ import annotations

import os
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parent.parent


def load_config(path: str | Path | None = None) -> dict:
    cfg_path = Path(path) if path else ROOT / "config.yaml"
    with cfg_path.open("r", encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh)
    cfg["_root"] = ROOT
    return cfg


CONFIG = load_config()


def db_backend(cfg: dict | None = None) -> str:
    return (cfg or CONFIG)["db"]["backend"].lower()


def t(prefix: str, table: str, cfg: dict | None = None) -> str:
    """Return a backend-specific qualified table name.

    PostgreSQL: quality.occurrence, reporting.report_occurrence, audit.audit_event
    SQLite:     quality_occurrence, report_report_occurrence, audit_audit_event
    """
    if db_backend(cfg) == "postgresql":
        schema = {"q": "quality", "r": "reporting", "a": "audit"}[prefix]
        return f"{schema}.{table}"
    db_prefix = {"q": "quality_", "r": "report_", "a": "audit_"}[prefix]
    return f"{db_prefix}{table}"


def data_path(rel: str, cfg: dict | None = None) -> Path:
    return ROOT / rel
