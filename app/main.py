"""Flask application, public read-only API, and authenticated Admin Portal shell."""
from __future__ import annotations

import csv
import io
import json
import logging

from functools import wraps

from flask import Flask, Response, g, jsonify, redirect, render_template, request, session, url_for
from werkzeug.middleware.proxy_fix import ProxyFix

from . import auth, basemap, db, queries, validation
from .config import CONFIG, ROOT

logging.basicConfig(level=logging.INFO, format='{"time":"%(asctime)s","level":"%(levelname)s","msg":"%(message)s"}')
log = logging.getLogger(__name__)


def create_app(cfg: dict | None = None) -> Flask:
    c = cfg or CONFIG
    app = Flask(__name__)
    app.config["BIODIV"] = c
    # Trust one reverse-proxy hop for scheme, client IP and subpath prefix.
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_prefix=1)
    auth.init_session(app, c)
    throttle = auth.LoginThrottle(
        max_attempts=int(c.get("security", {}).get("login_max_attempts", 5)),
        window_s=int(c.get("security", {}).get("login_window_seconds", 900)),
    )
    # Separate media provenance manifest — never merged into reporting.* scientific facts.
    manifest_path = ROOT / "app" / "static" / "media" / "manifest.json"
    try:
        media_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        media_manifest = {"schema_version": "1.0", "entries": [],
                          "provided_dataset": {"provenance": "provided_dataset"},
                          "segregation_policy": "No external imagery curated."}
    media_by_species = {e["species_id"]: e for e in media_manifest.get("entries", [])
                        if e.get("provenance") == "public_web"}

    @app.after_request
    def security_headers(resp):
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data:; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'"
        )
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        resp.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
        g.biodiv_https = request.is_secure
        if request.endpoint and (
            request.endpoint.startswith("admin_") or request.endpoint == "api_auth_me"
            or request.endpoint.startswith("api_validation_")
        ):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    def reader():
        return db.connect(c, role="reader")

    @app.errorhandler(400)
    @app.errorhandler(404)
    @app.errorhandler(500)
    def api_error(err):
        return jsonify({"error": getattr(err, "description", str(err))}), err.code

    @app.get("/")
    def index():
        try:
            conn = reader()
            try:
                overview = queries.overview(conn, c)
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001
            log.exception("Dashboard initial render failed")
            overview = {"report_version": None, "status": "error", "error": str(exc)}
        map_cfg = dict(c["map"])
        # Prefix-aware same-origin tile proxy (no external tile host in CSP).
        map_cfg["tile_url"] = request.script_root + "/api/map/tiles/{z}/{x}/{y}.png"
        map_cfg["min_zoom"] = basemap.MIN_ZOOM
        map_cfg["max_zoom"] = basemap.MAX_ZOOM
        return render_template("index.html", overview=overview,
                               app_name=c["app"]["name"], disclaimer=c["app"]["disclaimer"],
                               branding=c["branding"], map_cfg=map_cfg, limits=c["limits"],
                               admin_enabled=bool(c.get("security", {}).get("rbac_enabled")),
                               media_by_species=media_by_species,
                               media_manifest=media_manifest)

    @app.get("/admin/login")
    def admin_login():
        if auth.current_user(c):
            return redirect(url_for("admin_portal"))
        return render_template("admin_login.html", branding=c["branding"],
                               csrf_token=auth.csrf_token(), error=None)

    @app.post("/admin/login")
    def admin_login_post():
        if not auth.valid_csrf(request.form.get("csrf_token")):
            return render_template("admin_login.html", branding=c["branding"],
                                   csrf_token=auth.csrf_token(),
                                   error="Session expired. Please try again."), 400
        username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""
        ip = request.remote_addr or "unknown"
        if throttle.blocked(ip, username):
            return render_template("admin_login.html", branding=c["branding"],
                                   csrf_token=auth.csrf_token(),
                                   error="Too many attempts. Try again later."), 429
        user = auth.authenticate(username, password, auth.accounts_path(c))
        if not user:
            throttle.record(ip, username)
            return render_template("admin_login.html", branding=c["branding"],
                                   csrf_token=auth.csrf_token(),
                                   error="Invalid username or password."), 401
        session.clear()
        session["auth"] = user
        session.permanent = True
        auth.csrf_token()
        throttle.clear(ip, username)
        log.info("Admin Portal sign-in: %s (%s)", username, user["role"])
        return redirect(url_for("admin_portal"))

    @app.get("/admin")
    def admin_portal():
        user = auth.current_user(c)
        if not user:
            return redirect(url_for("admin_login"))
        try:
            conn = reader()
            try:
                overview = queries.overview(conn, c)
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001
            log.exception("Admin Portal overview failed")
            overview = {"report_version": None, "status": "error", "error": str(exc)}
        try:
            rev_conn = db.connect(c, role="reviewer")
            try:
                review_summary = validation.summary(rev_conn, c)
            finally:
                rev_conn.close()
        except Exception as exc:  # noqa: BLE001
            log.exception("Admin validation summary failed")
            review_summary = {"open_dq_issues": None, "resolved_dq_issues": None,
                              "draft_geo_admin2": None, "decisions_total": 0,
                              "by_decision": [], "recent_decisions": [], "error": str(exc)}
        return render_template(
            "admin_portal.html", branding=c["branding"], user=user,
            role_label=auth.ROLES[user["role"]], capabilities=auth.CAPABILITIES,
            csrf_token=auth.csrf_token(), overview=overview,
            review_summary=review_summary)

    @app.post("/admin/logout")
    def admin_logout():
        if not auth.valid_csrf(request.form.get("csrf_token")):
            return jsonify({"error": "invalid CSRF token"}), 400
        session.clear()
        return redirect(url_for("admin_login"))

    @app.get("/api/auth/me")
    def api_auth_me():
        user = auth.current_user(c)
        if not user:
            return jsonify({"authenticated": False, "role": "general_user",
                            "capabilities": auth.capabilities_for("general_user")})
        return jsonify({"authenticated": True, "username": user["username"],
                        "role": user["role"], "capabilities": user["capabilities"]})

    def require_capability(capability: str):
        def decorator(fn):
            @wraps(fn)
            def wrapper(*args, **kwargs):
                user = auth.current_user(c)
                if not user:
                    return jsonify({"error": "authentication required"}), 401
                if not auth.has_capability(user, capability):
                    return jsonify({"error": "insufficient privileges"}), 403
                g.review_user = user
                return fn(*args, **kwargs)
            return wrapper
        return decorator

    def reviewer_conn():
        return db.connect(c, role="reviewer")

    @app.get("/api/validation/queue")
    @require_capability("validate_data")
    def api_validation_queue():
        conn = reviewer_conn()
        try:
            return jsonify(validation.queue(
                conn, c, status=request.args.get("status", "open"),
                rule=request.args.get("rule"),
                entity_type=request.args.get("entity_type"),
                limit=request.args.get("limit", 50, type=int) or 50,
                offset=request.args.get("offset", 0, type=int) or 0))
        finally:
            conn.close()

    @app.get("/api/validation/summary")
    @require_capability("validate_data")
    def api_validation_summary():
        conn = reviewer_conn()
        try:
            return jsonify(validation.summary(conn, c))
        finally:
            conn.close()

    @app.post("/api/validation/decision")
    @require_capability("validate_data")
    def api_validation_decision():
        payload = request.get_json(silent=True) or request.form
        token = request.headers.get("X-CSRF-Token") or payload.get("csrf_token")
        if not auth.valid_csrf(token):
            return jsonify({"error": "invalid CSRF token"}), 403
        try:
            conn = reviewer_conn()
            try:
                result = validation.record_decision(
                    conn, c, actor=g.review_user["username"], role=g.review_user["role"],
                    entity_type=payload.get("entity_type"),
                    entity_id=payload.get("entity_id"),
                    decision=payload.get("decision"),
                    note=payload.get("note"),
                )
            finally:
                conn.close()
        except (ValueError, LookupError) as exc:
            return jsonify({"error": str(exc)}), 400
        log.info("HITL decision %s by %s on %s:%s",
                 result["decision"]["decision"], g.review_user["username"],
                 result["decision"]["entity_type"], result["decision"]["entity_id"])
        return jsonify(result), 201

    @app.get("/api/species/gallery")
    def api_species_gallery():
        conn = reader()
        try:
            return jsonify(queries.species_gallery(
                conn, c, q=request.args.get("q", ""), group=request.args.get("group", ""),
                country=request.args.get("country", ""), status=request.args.get("status", ""),
                sort=request.args.get("sort", "records"),
                limit=request.args.get("limit", 24, type=int) or 24,
                offset=request.args.get("offset", 0, type=int) or 0))
        finally:
            conn.close()

    @app.get("/api/media/sources")
    def api_media_sources():
        """Explicit separation of provided dataset content, web imagery and AI-generated policy."""
        result = dict(media_manifest)
        result["basemap_provenance"] = {
            "provenance": "public_web",
            "source": "NIC BharatMaps, Govt. of India (Survey of India 1:50,000 base data)",
            "source_url": "https://bharatmaps.gov.in/",
            "purpose": "basemap_only_not_occurrence_evidence",
            "attribution": c["map"].get("tile_attribution"),
            "boundary_policy": c["map"].get("boundary_policy"),
            "tile_endpoint": request.script_root + "/api/map/tiles/{z}/{x}/{y}.png",
        }
        return jsonify(result)

    @app.get("/api/glossary")
    def api_glossary():
        """Controlled vocabularies from the draft definitions + provenance policy."""
        import yaml
        defs = yaml.safe_load((ROOT / c["data"]["definitions"]).read_text(encoding="utf-8"))
        return jsonify({
            "conservation_status": defs.get("master_tables", {}).get("conservation_status", []),
            "taxon_groups": defs.get("master_tables", {}).get("taxon_group", []),
            "taxon_rank": defs.get("master_tables", {}).get("taxon_rank", []),
            "definitions_version": defs.get("version"),
            "definitions_status": defs.get("status"),
            "caveat": defs.get("caveat"),
            "provenance_policy": media_manifest.get("segregation_policy"),
        })

    @app.get("/api/health")
    def health():
        try:
            conn = reader()
            try:
                version = queries.current_version(conn, c)
                conn.execute("SELECT 1")
            finally:
                conn.close()
            return jsonify({"status": "ok", "db": "ok", "report_version": version})
        except Exception as exc:  # noqa: BLE001
            log.exception("Health check failed")
            return jsonify({"status": "error", "db": "error", "error": str(exc)}), 503

    @app.get("/api/overview")
    def api_overview():
        conn = reader()
        try:
            return jsonify(queries.overview(conn, c))
        finally:
            conn.close()

    @app.get("/api/geography")
    def api_geography():
        conn = reader()
        try:
            return jsonify(queries.geography(conn, c, country=request.args.get("country"),
                                             admin1=request.args.get("admin1"),
                                             admin2=request.args.get("admin2")))
        finally:
            conn.close()

    @app.get("/api/taxa")
    def api_taxa():
        conn = reader()
        try:
            return jsonify(queries.taxa(conn, c, group=request.args.get("group"),
                                        family=request.args.get("family"),
                                        genus=request.args.get("genus")))
        finally:
            conn.close()

    @app.get("/api/occurrences")
    def api_occurrences():
        try:
            page = int(request.args.get("page", 1))
            page_size = int(request.args.get("page_size", c["limits"]["page_size"]))
        except ValueError:
            return jsonify({"error": "page and page_size must be integers"}), 400
        conn = reader()
        try:
            return jsonify(queries.occurrences(conn, c, filters=dict(request.args),
                                               page=page, page_size=page_size))
        finally:
            conn.close()

    @app.get("/api/species/<species_id>")
    def api_species(species_id):
        conn = reader()
        try:
            data = queries.species_detail(conn, species_id, c)
            if not data:
                return jsonify({"error": "species not found"}), 404
            return jsonify(data)
        finally:
            conn.close()

    @app.get("/api/dq/report")
    def api_dq_report():
        conn = reader()
        try:
            return jsonify(queries.dq_report(conn, c, batch=request.args.get("batch")))
        finally:
            conn.close()

    @app.get("/api/map/points")
    def api_map_points():
        conn = reader()
        try:
            return jsonify(queries.map_points(conn, c, filters=dict(request.args)))
        finally:
            conn.close()

    @app.get("/api/map/tiles/<int:z>/<int:x>/<int:y>.png")
    def api_map_tile(z, x, y):
        """Same-origin proxy for India-approved NIC BharatMaps basemap tiles."""
        return basemap.proxy_tile(c, z, x, y)

    @app.get("/api/export")
    def api_export():
        fmt = request.args.get("format", "csv").lower()
        if fmt not in ("csv", "json"):
            return jsonify({"error": "format must be csv or json"}), 400
        conn = reader()
        try:
            rows = queries.export_rows(conn, c, filters=dict(request.args))
        finally:
            conn.close()
        if fmt == "json":
            return Response(
                __import__("json").dumps(rows, ensure_ascii=False, indent=2),
                mimetype="application/json",
                headers={"Content-Disposition": 'attachment; filename="biodiversity_export.json"'},
            )
        buf = io.StringIO()
        cols = ["source_sheet", "source_row", "reference_code", "taxon_group",
                "reported_name", "accepted_name", "author", "rank", "family", "genus",
                "country", "admin1", "admin2", "region", "year", "conservation_code",
                "conservation_status_raw", "altitude_m", "lower_elevation_m",
                "upper_elevation_m", "latitude", "longitude", "protected_area",
                "location", "uses", "habitat", "remarks", "distribution_note",
                "provenance_note"]
        writer = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
        return Response(buf.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": 'attachment; filename="biodiversity_export.csv"'})

    return app


app = create_app()


if __name__ == "__main__":
    app.run(host=CONFIG["app"]["host"], port=CONFIG["app"]["port"], debug=False)
