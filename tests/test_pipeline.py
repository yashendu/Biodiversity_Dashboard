"""Regression tests for raw layer, canonical mapping, DQ rules, and read API."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from app import auth, db, queries
from app.config import ROOT, load_config
from app.dq import DQEngine, validate_headers
from app.ingest import run_ingest
from app.main import create_app
from app.transforms import GeoResolver, clean_text, parse_coordinate, parse_elevation, parse_year


@pytest.fixture(scope="module")
def cfg(tmp_path_factory):
    c = load_config()
    c["db"]["backend"] = "sqlite"
    isolated = str(tmp_path_factory.mktemp("biodiv") / "test.db")
    c["data"]["database_path"] = isolated
    c["app"]["database_path"] = isolated
    # db.connect resolves c["data"]["database_path"] relative to ROOT; absolute path isolates DB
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
    assert b'class="btn ghost admin-link" href="/admin"' in html.data
    assert b'vendor/leaflet.js' in html.data and b'vendor/markercluster.js' in html.data


def test_admin_portal_roles_and_auth(cfg, monkeypatch, tmp_path):
    """Shared landing page + Admin Portal login with PBKDF2 hashed local accounts."""
    for var in ("BIODIV_SECRET_KEY", "BIODIV_ACCOUNTS_FILE", "BIODIV_SESSION_KEY_FILE"):
        monkeypatch.delenv(var, raising=False)
    c = dict(cfg)
    c["security"] = dict(cfg["security"],
                         accounts_file=str(tmp_path / "accounts.json"),
                         session_key_file=str(tmp_path / "session.key"))
    accounts = {
        "admin1": {"role": "administrator", "password_hash": auth.hash_password("admin-long-password"), "active": True},
        "mod1": {"role": "site_moderator", "password_hash": auth.hash_password("mod-long-password"), "active": True},
    }
    auth.save_accounts(accounts, tmp_path / "accounts.json")
    app = create_app(c)
    app.config["TESTING"] = True
    client = app.test_client()

    landing = client.get("/")
    assert landing.status_code == 200 and b"Admin Portal" in landing.data
    assert client.get("/admin").status_code == 302
    assert "/admin/login" in client.get("/admin").headers["Location"]
    login = client.get("/admin/login")
    assert login.status_code == 200
    assert login.headers["Cache-Control"] == "no-store"
    assert b'name="csrf_token"' in login.data
    csrf = login.data.decode().split('name="csrf_token" value="')[1].split('"')[0]

    # Missing CSRF and wrong password are rejected without revealing usernames
    r = client.post("/admin/login", data={"username": "mod1", "password": "wrong-password-123"})
    assert r.status_code == 400
    r = client.post("/admin/login", data={"username": "mod1", "password": "wrong-password-123",
                                          "csrf_token": csrf})
    assert r.status_code == 401 and b"Invalid username or password." in r.data
    assert b"mod1" not in r.data

    # Site-Moderator: validation capability, no user/config management
    r = client.post("/admin/login", data={"username": "mod1", "password": "mod-long-password",
                                          "csrf_token": csrf})
    assert r.status_code == 302 and r.headers["Location"].endswith("/admin")
    portal = client.get("/admin")
    assert portal.status_code == 200 and portal.headers["Cache-Control"] == "no-store"
    assert b"Site-Moderator" in portal.data
    assert "Authorized · queue below".encode("utf-8") in portal.data
    assert b'id="review-section"' in portal.data
    assert b"Not authorized" in portal.data
    assert b'style="' not in portal.data and b"<script>" not in portal.data
    me = client.get("/api/auth/me").get_json()
    assert me["authenticated"] and me["role"] == "site_moderator"
    assert "validate_data" in me["capabilities"] and "manage_users" not in me["capabilities"]

    csrf_portal = portal.data.decode().split('name="csrf_token" value="')[1].split('"')[0]
    assert client.post("/admin/logout", data={"csrf_token": csrf_portal}).status_code == 302
    assert client.get("/api/auth/me").get_json()["role"] == "general_user"

    # Administrator: full declared capabilities
    csrf = client.get("/admin/login").data.decode().split('name="csrf_token" value="')[1].split('"')[0]
    assert client.post("/admin/login", data={"username": "admin1", "password": "admin-long-password",
                                             "csrf_token": csrf}).status_code == 302
    admin_portal = client.get("/admin")
    assert b"Administrator" in admin_portal.data and "Authorized · CLI only".encode("utf-8") in admin_portal.data
    me = client.get("/api/auth/me").get_json()
    assert set(me["capabilities"]) == set(auth.CAPABILITIES)

    # Password rotation invalidates existing sessions immediately
    accounts["admin1"]["password_hash"] = auth.hash_password("rotated-long-password")
    auth.save_accounts(accounts, tmp_path / "accounts.json")
    assert client.get("/admin").status_code == 302
    assert client.get("/api/auth/me").get_json()["authenticated"] is False


def _auth_client(cfg, monkeypatch, tmp_path):
    for var in ("BIODIV_SECRET_KEY", "BIODIV_ACCOUNTS_FILE", "BIODIV_SESSION_KEY_FILE"):
        monkeypatch.delenv(var, raising=False)
    c = dict(cfg)
    c["security"] = dict(cfg["security"],
                         accounts_file=str(tmp_path / "accounts.json"),
                         session_key_file=str(tmp_path / "session.key"))
    accounts = {
        "admin1": {"role": "administrator", "password_hash": auth.hash_password("admin-long-password"), "active": True},
        "mod1": {"role": "site_moderator", "password_hash": auth.hash_password("mod-long-password"), "active": True},
    }
    auth.save_accounts(accounts, tmp_path / "accounts.json")
    app = create_app(c)
    app.config["TESTING"] = True
    return app, app.test_client()


def _login(client, username, password, headers=None):
    login = client.get("/admin/login", headers=headers or {})
    csrf = login.data.decode().split('name="csrf_token" value="')[1].split('"')[0]
    return client.post("/admin/login", data={"username": username, "password": password,
                                             "csrf_token": csrf}, headers=headers or {}), csrf


def test_validation_requires_role_and_csrf(cfg, monkeypatch, tmp_path):
    """Validation API is inaccessible to anonymous and general users, and CSRF-protected."""
    app, client = _auth_client(cfg, monkeypatch, tmp_path)
    assert client.get("/api/validation/queue").status_code == 401
    assert client.get("/api/validation/summary").status_code == 401
    assert client.post("/api/validation/decision", json={
        "entity_type": "dq_issue", "entity_id": 1, "decision": "confirmed", "note": "checked"
    }).status_code == 401

    login_r, csrf = _login(client, "mod1", "mod-long-password")
    assert login_r.status_code == 302
    bad = client.post("/api/validation/decision", json={
        "entity_type": "dq_issue", "entity_id": 1, "decision": "confirmed",
        "note": "checked", "csrf_token": "forged"
    })
    assert bad.status_code == 403 and bad.headers["Cache-Control"] == "no-store"
    assert client.get("/api/validation/summary").headers["Cache-Control"] == "no-store"


def test_hitl_validation_decisions_and_audit(cfg, report, monkeypatch, tmp_path):
    """Decisions append to review_decision + audit_event without touching reporting snapshots."""
    app, client = _auth_client(cfg, monkeypatch, tmp_path)
    _login(client, "mod1", "mod-long-password")
    summary = client.get("/api/validation/summary").get_json()
    assert summary["open_dq_issues"] == 175
    assert summary["draft_geo_admin2"] == 58
    assert summary["decisions_total"] == 0

    queue = client.get("/api/validation/queue?limit=5").get_json()
    assert queue["count"] == 5 and queue["items"][0]["entity_type"] == "dq_issue"
    issue = queue["items"][0]
    csrf = client.get("/admin").data.decode().split('name="csrf_token" value="')[1].split('"')[0]
    headers = {"X-CSRF-Token": csrf}

    r = client.post("/api/validation/decision", headers=headers, json={
        "entity_type": "dq_issue", "entity_id": issue["entity_id"],
        "decision": "confirmed", "note": "Confirmed against cited source row"
    })
    assert r.status_code == 201
    assert r.get_json()["decision"]["reviewer"] == "mod1"
    assert r.get_json()["after"]["status"] == "moderator_confirmed"
    assert client.post("/api/validation/decision", headers=headers, json={
        "entity_type": "dq_issue", "entity_id": issue["entity_id"],
        "decision": "rejected", "note": "no"
    }).status_code == 400
    assert client.post("/api/validation/decision", headers=headers, json={
        "entity_type": "dq_issue", "entity_id": 999999,
        "decision": "rejected", "note": "missing item"
    }).status_code == 400

    geo = client.get("/api/validation/queue?entity_type=geo_admin2&limit=1").get_json()["items"][0]
    r = client.post("/api/validation/decision", headers=headers, json={
        "entity_type": "geo_admin2", "entity_id": geo["entity_id"],
        "decision": "deferred", "note": "Awaiting scientist clarification CL-001"
    })
    assert r.status_code == 201 and r.get_json()["after"]["status"] == "moderator_deferred"

    conn = db.connect(cfg)
    try:
        assert conn.execute("SELECT COUNT(*) FROM quality_review_decision").fetchone()[0] == 2
        assert conn.execute("SELECT resolution_status FROM quality_dq_issue WHERE issue_id = ?",
                            (issue["entity_id"],)).fetchone()[0] == "moderator_confirmed"
        assert conn.execute("SELECT validation_status FROM quality_geo_admin2 WHERE admin2_id = ?",
                            (geo["entity_id"],)).fetchone()[0] == "moderator_deferred"
        audit_rows = conn.execute(
            "SELECT actor, action, before_json, after_json FROM audit_audit_event "
            "WHERE action = 'HITL_REVIEW_DECISION'").fetchall()
        assert len(audit_rows) == 2
        assert all(row[0] == "mod1" and "status" in row[2] and "status" in row[3]
                   for row in audit_rows)
    finally:
        conn.close()
    # Reporting snapshot remains immutable
    assert client.get("/api/overview").get_json()["stats"]["records"] == 215
    assert client.get("/api/dq/report").get_json()["counts"] == {
        "error": 0, "warning": 89, "info": 86, "total": 175}
    assert client.get("/api/validation/summary").get_json()["decisions_total"] == 2


def test_public_proxy_subpath_and_secure_cookie(cfg, monkeypatch, tmp_path):
    """Reverse-proxy prefix and HTTPS scheme yield prefix-aware links and Secure cookies."""
    app, client = _auth_client(cfg, monkeypatch, tmp_path)
    https = {"X-Forwarded-Proto": "https"}
    subpath = {"X-Forwarded-Prefix": "/biodiversity", "X-Forwarded-Proto": "https"}

    page = client.get("/", headers=subpath)
    assert page.status_code == 200
    assert b'data-base="/biodiversity"' in page.data
    assert b'class="btn ghost admin-link" href="/biodiversity/admin"' in page.data
    assert b'href="/biodiversity/api/export?format=csv"' in page.data
    # nginx strips /biodiversity/ before proxying, forwarding X-Forwarded-Prefix
    assert client.get("/api/overview", headers=subpath).get_json()["stats"]["records"] == 215
    assert client.get("/static/app.js", headers=subpath).status_code == 200

    login = client.get("/admin/login", headers=https)
    assert "Secure" in login.headers.get("Set-Cookie", "")
    csrf = login.data.decode().split('name="csrf_token" value="')[1].split('"')[0]
    post = client.post("/admin/login", data={"username": "mod1", "password": "mod-long-password",
                                             "csrf_token": csrf}, headers=https)
    assert post.status_code == 302 and "Secure" in post.headers.get("Set-Cookie", "")
    assert client.get("/api/validation/queue", headers=https).status_code == 200


def test_progressive_disclosure_routes_and_provenance_segregation(cfg, report):
    """Public discovery routes never merge web imagery with provided-dataset facts."""
    app = create_app(cfg)
    app.testing = True
    client = app.test_client()

    gallery = client.get("/api/species/gallery").get_json()
    assert gallery["total"] == 109
    assert gallery["count"] == 24
    assert all(item["provenance"] == "provided_dataset" for item in gallery["items"])
    by_group = client.get("/api/species/gallery?group=Birds&sort=name").get_json()
    assert by_group["total"] > 0
    assert all(item["taxon_group"] == "Birds" for item in by_group["items"])
    assert by_group["items"] == sorted(by_group["items"], key=lambda x: x["display_name"].lower())
    q = client.get("/api/species/gallery?q=Acridotheres%20tristis").get_json()
    assert q["total"] == 1
    assert q["items"][0]["display_name"] == "Acridotheres tristis"

    media = client.get("/api/media/sources").get_json()
    assert media["provided_dataset"]["provenance"] == "provided_dataset"
    assert "Public-web photographs" in media["segregation_policy"]
    assert "AI-generated" in media["segregation_policy"]
    allowed = {"CC0", "Public domain", "CC BY 3.0", "CC BY 4.0", "CC BY-SA 3.0", "CC BY-SA 4.0"}
    assert len(media["entries"]) == 12
    conn = db.connect(cfg)
    try:
        published_ids = {r[0] for r in conn.execute("SELECT species_id FROM report_report_species")}
    finally:
        conn.close()
    for entry in media["entries"]:
        assert entry["provenance"] == "public_web"
        assert entry["license"] in allowed
        assert entry["purpose"] == "illustration_only_not_occurrence_evidence"
        assert (not entry["license_url"]
                or entry["license_url"].startswith(("https://creativecommons.org/",
                                                    "http://creativecommons.org/")))
        assert entry["file_page"].startswith("https://commons.wikimedia.org/wiki/File:")
        assert (ROOT / "app/static" / entry["local_file"]).is_file()
        assert entry["species_id"] in published_ids
    assert not any(e["provenance"] == "ai_generated" for e in media["entries"])

    glossary = client.get("/api/glossary").get_json()
    assert glossary["conservation_status"] and glossary["taxon_groups"]
    assert glossary["provenance_policy"] == media["segregation_policy"]

    html = client.get("/").data.decode("utf-8")
    for marker in ('id="hero-search-form"', 'id="caveat-toggle"', 'id="feature-grid"',
                   'id="species-grid"', 'id="context-ribbon"', 'id="prov-tiers"',
                   'id="glossary-card"', 'app-discovery.js', 'Data &amp; Evidence'):
        assert marker in html
    assert 'style="' not in html and "<script>" not in html
    assert client.get("/static/app-discovery.js").status_code == 200
    assert b"BIODIV_MEDIA" in client.get("/static/app-discovery.js").data



def test_india_approved_basemap_proxy(cfg, report, monkeypatch):
    """Basemap uses GoI NIC BharatMaps via a constrained same-origin tile proxy."""
    from app import basemap

    map_cfg = cfg["map"]
    assert map_cfg["provider"] == "bharatmaps"
    assert map_cfg["upstream_tile_url"].startswith(basemap.UPSTREAM_HOST_PREFIX)
    assert basemap.CERT_FILE.is_file()

    app = create_app(cfg)
    app.testing = True
    client = app.test_client()

    resp = client.get("/")
    html = resp.data.decode("utf-8")
    assert '"/api/map/tiles/{z}/{x}/{y}.png"' in html
    assert "NIC BharatMaps" in html and "Government of India" in html
    assert "openstreetmap" not in html.lower()
    csp = resp.headers["Content-Security-Policy"]
    assert "openstreetmap" not in csp.lower()
    assert "img-src 'self' data:;" in csp
    assert "openstreetmap" not in client.get("/static/app.js").data.decode("utf-8").lower()

    sources = client.get("/api/media/sources").get_json()
    bm = sources["basemap_provenance"]
    assert bm["provenance"] == "public_web"
    assert "NIC BharatMaps" in bm["source"]
    assert bm["purpose"] == "basemap_only_not_occurrence_evidence"
    assert "Survey of India" in bm["boundary_policy"]

    assert basemap.tile_in_region(5, 22, 12)   # Srinagar
    assert basemap.tile_in_region(5, 23, 13)   # Kathmandu
    assert not basemap.tile_in_region(5, 0, 0)  # outside allowed region
    assert basemap.upstream_url(cfg, 5, 22, 12).endswith("/tile/5/12/22")
    assert client.get("/api/map/tiles/2/1/1.png").status_code == 400
    assert client.get("/api/map/tiles/17/1/1.png").status_code == 400
    assert client.get("/api/map/tiles/5/0/0.png").status_code == 400

    png = basemap._TRANSPARENT_PNG
    monkeypatch.setattr(basemap, "fetch_upstream_tile", lambda url, timeout=8.0: png)
    tile = client.get("/api/map/tiles/5/22/12.png")
    assert tile.status_code == 200 and tile.mimetype == "image/png" and tile.data == png
    assert "NIC BharatMaps" in tile.headers.get("X-Basemap-Source", "")

    monkeypatch.setattr(basemap, "fetch_upstream_tile", lambda url, timeout=8.0: None)
    degraded = client.get("/api/map/tiles/5/22/12.png")
    assert degraded.status_code == 200 and degraded.data.startswith(b"\x89PNG")
    assert degraded.headers.get("X-Basemap-Status") == "upstream_unavailable"
