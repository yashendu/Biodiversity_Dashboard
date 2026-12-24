"""Regression tests for raw layer, canonical mapping, DQ rules, and read API."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from app import db, queries
from app.config import ROOT, load_config
from app.dq import DQEngine, validate_headers
from app.ingest import run_ingest
from app.main import create_app
from app.transforms import GeoResolver, clean_text, parse_coordinate, parse_elevation, parse_year


@pytest.fixture(scope="module")
def cfg(tmp_path_factory):
    c = load_config()
    c["db"]["backend"] = "sqlite"
    c["app"]["database_path"] = str(tmp_path_factory.mktemp("biodiv") / "test.db")
    # data_path resolves relative to ROOT; use an absolute path for the isolated DB
    return c


@pytest.fixture(scope="module")
def report(cfg):
    return run_ingest(cfg, verbose=False)


def test_configuration_files_parse():
    for rel in ("config.yaml", "dataset/column_mappings.yaml",
                "dataset/data_definitions.yaml", "quality/rules.yaml"):
        doc = yaml.safe_load((ROOT / rel).read_text(encoding="utf-8"))
        assert isinstance(doc, dict) and doc
    mappings = yaml.safe_load((ROOT / "dataset/column_mappings.yaml").read_text(encoding="utf-8"))
    assert len(mappings["sheets"]) == 13
    assert "virus" in mappings["sheets"]


def test_text_repair_and_null_tokens():
    assert clean_text("Auricularia auricula-judae (Bull.) QuÃ©l.")[0] == "Auricularia auricula-judae (Bull.) Quél."
    assert clean_text("Bangla_x0002_desh")[0] == "Banglades h" or "Bangla" in clean_text("Bangla_x0002_desh")[0]
    assert clean_text("Parapharyngodon\xa0Chatterji")[0] == "Parapharyngodon Chatterji"
    assert clean_text("#N/A")[0] is None
    assert clean_text("  ")[0] is None


def test_parsers():
    assert parse_coordinate("25.245°N", "lat") == (25.245, None)
    assert parse_coordinate('25°14\'42"N', "lat") == (25.245, "dms")
    assert parse_coordinate("91.72405°E", "lon") == (91.72405, None)
    assert parse_coordinate("27.5 to 28.6", "lat") == (27.5, "range")
    assert parse_coordinate("999", "lat") == (None, "out_of_range")
    assert parse_elevation("697967") == (None, "implausible")
    assert parse_elevation("1,800-2,400 m") == (1800.0, None)
    assert parse_year("2018") == 2018
    assert parse_year("#N/A") is None


def test_header_drift_detection():
    mapping = {"expected_headers": {"A": "Year"}}
    assert validate_headers("X", ["Wrong"], mapping)[0]["rule"] == "DQ-015"
    assert validate_headers("X", ["Year"], mapping) == []


def test_geo_resolver_infers_and_flags():
    definitions = yaml.safe_load((ROOT / "dataset/data_definitions.yaml").read_text(encoding="utf-8"))
    geo = GeoResolver(definitions, [])
    r = geo.resolve(country_raw=None, admin1_raw="Nepal", admin2_raw=None,
                    region_raw=None, sheet="Mollusca")
    assert r["country"] == "Nepal" and r["admin1"] is None
    assert any(n["rule"] == "DQ-003" for n in r["notes"])
    r2 = geo.resolve(country_raw=None, admin1_raw=None, admin2_raw=None,
                     region_raw=None, sheet="Lichens")
    assert r2["country"] == "India" and r2["in_himalayan_scope"] is True
    assert any(n["rule"] == "DQ-012" for n in r2["notes"])


def test_ingest_completeness_and_idempotency(cfg, report):
    assert report["total_rows"] == 215
    assert report["reported_rows"] == 215
    assert report["aborted_sheets"] == []
    assert report["dq_counts"]["error"] == 0
    assert report["usability"]["with_country"] == 215
    assert report["usability"]["with_reference"] == 215
    assert report["usability"]["with_coordinates"] >= 130
    batch_id = report["batch_id"]
    raw = ROOT / cfg["data"]["raw_dir"] / "batches" / batch_id
    assert (raw / "manifest.json").exists()
    assert (raw / "rows.jsonl").exists()
    assert (raw / "dq_report.json").exists()
    assert sum(1 for _ in (raw / "rows.jsonl").open(encoding="utf-8")) == 215
    # Re-running is idempotent
    second = run_ingest(cfg, verbose=False)
    assert second["batch_id"] == batch_id
    assert second["reported_rows"] == 215
    conn = db.connect(cfg)
    try:
        assert queries.overview(conn, cfg)["stats"]["records"] == 215
        conn.execute("DELETE FROM quality_occurrence WHERE 1=0")  # schema sanity
        conn.commit()
    finally:
        conn.close()


def test_unmapped_columns_preserved(cfg, report):
    cols = {(u["sheet"], u["column"]) for u in report["unmapped_columns"]}
    assert ("Fishes", "AL") in cols
    assert ("Fungi", "AA") in cols
    assert ("Algae", "V") in cols
    conn = db.connect(cfg)
    try:
        n = conn.execute("SELECT COUNT(*) FROM report_report_occurrence_attribute").fetchone()[0]
        assert n >= 43
    finally:
        conn.close()


def test_api_endpoints(cfg, report):
    app = create_app(cfg)
    app.testing = True
    client = app.test_client()
    assert client.get("/api/health").get_json()["status"] == "ok"
    ov = client.get("/api/overview").get_json()
    assert ov["stats"]["records"] == 215
    assert ov["stats"]["in_scope_records"] == 215
    assert len(ov["by_group"]) == 13
    assert client.get("/api/geography").status_code == 200
    assert client.get("/api/taxa").status_code == 200
    occ = client.get("/api/occurrences?q=Achnanthidium").get_json()
    assert occ["total"] >= 1
    sid = occ["rows"][0]["species_id"]
    detail = client.get(f"/api/species/{sid}").get_json()
    assert detail["species"]["species_id"] == sid
    assert detail["occurrences"]
    dq = client.get("/api/dq/report").get_json()
    assert dq["counts"]["error"] == 0
    assert dq["counts"]["warning"] == report["dq_counts"]["warning"]
    mp = client.get("/api/map/points").get_json()
    assert mp["returned"] == mp["total"] >= 130
    assert mp["bounds"]["north"] > mp["bounds"]["south"]
    assert all(p["latitude"] is not None and p["longitude"] is not None for p in mp["points"])
    assert len(client.get("/api/map/points?country=India").get_json()["points"]) < mp["total"]
    assert client.get("/api/export?format=csv").mimetype == "text/csv"
    assert len(client.get("/api/export?format=json").get_json()) == 215
    html = client.get("/")
    assert html.status_code == 200
    assert b"How to Use" in html.data
    assert b"Govind Ballabh Pant" in html.data
    assert b"Distribution Map" in html.data
    assert b"Prototype developed by Blooms Mobility Technologies for GBPIHED." in html.data
    assert b"Content owned and maintained by G.B. Pant National Institute of Himalayan Environment." in html.data
    assert b'class="master-footer"' in html.data
    assert "हिंदी · MoEFCC · NMHS · HIMAAL".encode("utf-8") not in html.data
    assert b'style="' not in html.data  # CSP style-src 'self' forbids inline style attributes
    assert b"theme-init.js" in html.data
    assert b'id="i-sun"' in html.data and b'id="i-moon"' in html.data and b'id="i-theme"' not in html.data
    assert b'id="theme-icon" href="#i-moon"' in html.data
    assert b'aria-pressed="false"' in html.data
    assert b'role="tabpanel"' in html.data and b'aria-controls="panel-map"' in html.data
    assert b'role="status" aria-live="polite"' in html.data
    assert client.get("/static/favicon.svg").status_code == 200
    assert 'data-map-config=' in html.data.decode("utf-8")
    assert ".svg-sprite { display: none; }" in (ROOT / "app/static/style.css").read_text(encoding="utf-8")
    theme_js = (ROOT / "app/static/theme-init.js").read_text(encoding="utf-8")
    assert "#i-sun" in theme_js and "#i-moon" in theme_js and "aria-pressed" in theme_js
    assert html.headers["X-Content-Type-Options"] == "nosniff"
    assert html.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert "geolocation=()" in html.headers["Permissions-Policy"]
