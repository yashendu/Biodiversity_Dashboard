"""Flask application and public read-only API (reporting layer only)."""
from __future__ import annotations

import csv
import io
import logging

from flask import Flask, Response, jsonify, render_template, request

from . import db, queries
from .config import CONFIG

logging.basicConfig(level=logging.INFO, format='{"time":"%(asctime)s","level":"%(levelname)s","msg":"%(message)s"}')
log = logging.getLogger(__name__)


def create_app(cfg: dict | None = None) -> Flask:
    c = cfg or CONFIG
    app = Flask(__name__)
    app.config["BIODIV"] = c

    @app.after_request
    def security_headers(resp):
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data: https://tile.openstreetmap.org https://*.tile.openstreetmap.org; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'"
        )
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        resp.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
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
        return render_template("index.html", overview=overview,
                               app_name=c["app"]["name"], disclaimer=c["app"]["disclaimer"],
                               branding=c["branding"], map_cfg=c["map"], limits=c["limits"])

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
