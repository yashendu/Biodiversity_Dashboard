"""Reporting-layer-only read queries for the public dashboard."""
from __future__ import annotations

from .config import CONFIG, t
from .db import row_as_dict, rows_as_dicts

FILTER_KEYS = ("q", "country", "admin1", "admin2", "group", "family", "status",
               "min_elev", "max_elev", "year", "reference", "in_scope")


def _ph(cfg: dict) -> str:
    return "%s" if cfg["db"]["backend"].lower() == "postgresql" else "?"


def current_version(conn, cfg: dict | None = None) -> str | None:
    c = cfg or CONFIG
    row = conn.execute(
        f"SELECT report_version FROM {t('r','report_snapshot',c)} "
        "ORDER BY published_at DESC, report_version DESC LIMIT 1"
    ).fetchone()
    return row[0] if row else None


def _where(filters: dict, cfg: dict, alias: str = "") -> tuple[str, list]:
    clauses, params = [], []
    ph = _ph(cfg)
    ref = lambda col: f"{alias}.{col}" if alias else col  # noqa: E731
    for field, col in [
        ("country", "country"), ("admin1", "admin1"), ("admin2", "admin2"),
        ("group", "taxon_group"), ("family", "family"), ("status", "conservation_code"),
        ("year", "year"), ("reference", "reference_code"),
    ]:
        val = filters.get(field)
        if val not in (None, "", "ALL"):
            clauses.append(f"{ref(col)} = {ph}")
            params.append(val)
    if filters.get("q"):
        like = f"%{filters['q'].strip()}%"
        cols = ["reported_name", "accepted_name", "family", "admin2", "admin1", "reference_code"]
        clauses.append("(" + " OR ".join(f"{ref(c)} LIKE {ph}" for c in cols) + ")")
        params.extend([like] * len(cols))
    if filters.get("min_elev") not in (None, ""):
        clauses.append(f"COALESCE({ref('lower_elevation_m')}, {ref('altitude_m')}) >= {ph}")
        try:
            params.append(float(filters["min_elev"]))
        except ValueError:
            clauses.pop()
    if filters.get("max_elev") not in (None, ""):
        clauses.append(f"COALESCE({ref('upper_elevation_m')}, {ref('altitude_m')}) <= {ph}")
        try:
            params.append(float(filters["max_elev"]))
        except ValueError:
            clauses.pop()
    if str(filters.get("in_scope", "")).lower() in ("1", "true", "yes"):
        clauses.append(f"{ref('in_himalayan_scope')} IS TRUE")
    return (" AND ".join(clauses), params)


def overview(conn, cfg: dict | None = None) -> dict:
    c = cfg or CONFIG
    version = current_version(conn, c)
    if not version:
        return {"report_version": None, "status": "no_published_snapshot"}
    ph = _ph(c)
    cur = conn.execute(
        f"SELECT * FROM {t('r','report_snapshot',c)} WHERE report_version = {ph}", (version,)
    )
    snap = row_as_dict(cur, cur.fetchone()) or {}
    occ = t("r", "report_occurrence", c)
    sp = t("r", "report_species", c)

    def agg(col):
        return rows_as_dicts(conn.execute(
            f"SELECT {col} AS label, COUNT(*) AS count FROM {occ} "
            f"WHERE report_version = {ph} AND {col} IS NOT NULL GROUP BY {col} ORDER BY count DESC, label",
            (version,),
        ))

    cur = conn.execute(
        f"SELECT COUNT(*) AS records, COUNT(DISTINCT species_id) AS species, "
        "COUNT(DISTINCT taxon_group) AS groups, COUNT(DISTINCT country) AS countries, "
        "COUNT(DISTINCT admin1) AS admin1_count, COUNT(DISTINCT admin2) AS admin2_count, "
        "COUNT(DISTINCT reference_code) AS publications, "
        "SUM(CASE WHEN latitude IS NOT NULL AND longitude IS NOT NULL THEN 1 ELSE 0 END) AS with_coords, "
        "SUM(CASE WHEN conservation_code IS NOT NULL THEN 1 ELSE 0 END) AS with_status, "
        "SUM(CASE WHEN lower_elevation_m IS NOT NULL OR upper_elevation_m IS NOT NULL OR altitude_m IS NOT NULL "
        "THEN 1 ELSE 0 END) AS with_elevation, "
        "SUM(CASE WHEN in_himalayan_scope IS TRUE THEN 1 ELSE 0 END) AS in_scope_records "
        f"FROM {occ} WHERE report_version = {ph}", (version,)
    )
    stats = row_as_dict(cur, cur.fetchone())
    return {
        "report_version": version,
        "snapshot": snap,
        "stats": stats,
        "by_group": agg("taxon_group"),
        "by_country": agg("country"),
        "by_admin1": agg("admin1"),
        "by_status": agg("conservation_code"),
        "species_count": conn.execute(
            f"SELECT COUNT(*) FROM {sp} WHERE report_version = {ph}", (version,)
        ).fetchone()[0],
    }


def geography(conn, cfg: dict | None = None, *, country=None, admin1=None, admin2=None) -> dict:
    c = cfg or CONFIG
    version = current_version(conn, c)
    ph = _ph(c)
    occ = t("r", "report_occurrence", c)
    base = f"FROM {occ} WHERE report_version = {ph}"
    params = [version]
    if country:
        base += f" AND country = {ph}"; params.append(country)
    if admin1:
        base += f" AND admin1 = {ph}"; params.append(admin1)
    if admin2:
        base += f" AND admin2 = {ph}"; params.append(admin2)
    countries = rows_as_dicts(conn.execute(
        f"SELECT country AS name, COUNT(*) AS records, COUNT(DISTINCT species_id) AS species "
        f"{base} GROUP BY country ORDER BY records DESC", params))
    states = rows_as_dicts(conn.execute(
        f"SELECT country, admin1 AS name, COUNT(*) AS records, COUNT(DISTINCT species_id) AS species "
        f"{base} AND admin1 IS NOT NULL GROUP BY country, admin1 ORDER BY records DESC", params))
    districts = rows_as_dicts(conn.execute(
        f"SELECT country, admin1, admin2 AS name, COUNT(*) AS records, "
        "COUNT(DISTINCT species_id) AS species "
        f"{base} AND admin2 IS NOT NULL GROUP BY country, admin1, admin2 ORDER BY records DESC", params))
    by_group = rows_as_dicts(conn.execute(
        f"SELECT taxon_group AS name, COUNT(*) AS records {base} GROUP BY taxon_group ORDER BY records DESC", params))
    return {"report_version": version, "countries": countries, "admin1": states,
            "admin2": districts, "by_group": by_group}


def taxa(conn, cfg: dict | None = None, *, group=None, family=None, genus=None) -> dict:
    c = cfg or CONFIG
    version = current_version(conn, c)
    ph = _ph(c)
    occ = t("r", "report_occurrence", c)
    sp = t("r", "report_species", c)
    base = f"FROM {occ} WHERE report_version = {ph}"
    params = [version]
    for key, col in (("group", "taxon_group"), ("family", "family"), ("genus", "genus")):
        val = {"group": group, "family": family, "genus": genus}[key]
        if val:
            base += f" AND {col} = {ph}"; params.append(val)
    groups = rows_as_dicts(conn.execute(
        f"SELECT taxon_group AS name, COUNT(*) AS records, COUNT(DISTINCT species_id) AS species "
        f"{base} GROUP BY taxon_group ORDER BY records DESC", params))
    families = rows_as_dicts(conn.execute(
        f"SELECT taxon_group, family AS name, COUNT(*) AS records, COUNT(DISTINCT species_id) AS species "
        f"{base} AND family IS NOT NULL GROUP BY taxon_group, family ORDER BY records DESC", params))
    genera = rows_as_dicts(conn.execute(
        f"SELECT taxon_group, family, genus AS name, COUNT(*) AS records, "
        "COUNT(DISTINCT species_id) AS species "
        f"{base} AND genus IS NOT NULL GROUP BY taxon_group, family, genus ORDER BY records DESC", params))
    species = rows_as_dicts(conn.execute(
        f"SELECT s.species_id, s.taxon_group, s.reported_name, s.accepted_name, s.author, "
        "s.rank, s.family, s.genus, s.common_name_en, s.common_name_hi, s.vernacular_name, "
        "s.occurrence_count FROM " + sp + " s WHERE s.report_version = " + ph +
        (" AND s.taxon_group = " + ph if group else "") +
        (" AND s.family = " + ph if family else "") +
        (" AND s.genus = " + ph if genus else "") +
        " ORDER BY s.taxon_group, s.accepted_name LIMIT 500",
        (version, *[v for v in (group, family, genus) if v]),
    ))
    return {"report_version": version, "groups": groups, "families": families,
            "genera": genera, "species": species}


def occurrences(conn, cfg: dict | None = None, *, filters: dict | None = None,
                page: int = 1, page_size: int = 50) -> dict:
    c = cfg or CONFIG
    version = current_version(conn, c)
    ph = _ph(c)
    occ = t("r", "report_occurrence", c)
    page = max(1, int(page))
    page_size = max(1, min(int(page_size), c["limits"]["max_page_size"]))
    where, params = _where(filters or {}, c)
    sql_where = f"report_version = {ph}" + (f" AND {where}" if where else "")
    total = conn.execute(f"SELECT COUNT(*) FROM {occ} WHERE {sql_where}", (version, *params)).fetchone()[0]
    rows = rows_as_dicts(conn.execute(
        f"SELECT * FROM {occ} WHERE {sql_where} "
        "ORDER BY taxon_group, COALESCE(accepted_name, reported_name), admin2 "
        f"LIMIT {ph} OFFSET {ph}",
        (version, *params, page_size, (page - 1) * page_size),
    ))
    return {"report_version": version, "total": total, "page": page,
            "page_size": page_size, "rows": rows}


def species_detail(conn, species_id: str, cfg: dict | None = None) -> dict | None:
    c = cfg or CONFIG
    version = current_version(conn, c)
    ph = _ph(c)
    occ = t("r", "report_occurrence", c)
    sp = t("r", "report_species", c)
    cur = conn.execute(
        f"SELECT * FROM {sp} WHERE report_version = {ph} AND species_id = {ph}", (version, species_id)
    )
    meta = row_as_dict(cur, cur.fetchone())
    if not meta:
        return None
    rows = rows_as_dicts(conn.execute(
        f"SELECT * FROM {occ} WHERE report_version = {ph} AND species_id = {ph} "
        "ORDER BY source_sheet, source_row", (version, species_id),
    ))
    attrs = rows_as_dicts(conn.execute(
        f"SELECT * FROM {t('r','report_occurrence_attribute',c)} "
        f"WHERE report_version = {ph} AND occurrence_id IN ({','.join([ph]*len(rows))})",
        (version, *[r["occurrence_id"] for r in rows]),
    )) if rows else []
    issues = rows_as_dicts(conn.execute(
        f"SELECT rule_id, severity, field, observed_value, message, clarification_id, source_sheet, source_row "
        f"FROM {t('r','report_dq_issue',c)} WHERE report_version = {ph} "
        f"AND occurrence_id IN ({','.join([ph]*len(rows))})",
        (version, *[r["occurrence_id"] for r in rows]),
    )) if rows else []
    return {"report_version": version, "species": dict(meta), "occurrences": rows,
            "attributes": attrs, "dq_issues": issues}


def dq_report(conn, cfg: dict | None = None, *, batch: str | None = None) -> dict:
    c = cfg or CONFIG
    version = batch or current_version(conn, c)
    ph = _ph(c)
    cur = conn.execute(
        f"SELECT * FROM {t('r','report_snapshot',c)} WHERE report_version = {ph}", (version,)
    )
    snap = row_as_dict(cur, cur.fetchone())
    if not snap:
        return {"report_version": version, "error": "unknown snapshot"}
    issues = rows_as_dicts(conn.execute(
        f"SELECT rule_id, severity, source_sheet, source_row, field, observed_value, "
        "message, clarification_id, occurrence_id "
        f"FROM {t('r','report_dq_issue',c)} WHERE report_version = {ph} "
        "ORDER BY severity, rule_id, source_sheet, source_row", (version,),
    ))
    by_rule = {}
    for i in issues:
        entry = by_rule.setdefault(i["rule_id"], {"rule_id": i["rule_id"],
                                                    "severity": i["severity"], "count": 0})
        entry["count"] += 1
    unmapped = [{"sheet": i["source_sheet"], "column": i["field"],
                 "header": i["observed_value"]}
                for i in issues if i["rule_id"] == "DQ-011"]
    return {"report_version": version, "snapshot": snap,
            "counts": {"error": snap["dq_error_count"], "warning": snap["dq_warning_count"],
                       "info": sum(1 for i in issues if i["severity"] == "info"),
                       "total": len(issues)},
            "by_rule": sorted(by_rule.values(), key=lambda r: (-r["count"], r["rule_id"])),
            "unmapped_columns": unmapped, "issues": issues[:500]}


def map_points(conn, cfg: dict | None = None, *, filters: dict | None = None) -> dict:
    """Georeferenced occurrences for the interactive distribution map."""
    c = cfg or CONFIG
    version = current_version(conn, c)
    ph = _ph(c)
    occ = t("r", "report_occurrence", c)
    where, params = _where(filters or {}, c)
    base = (f"report_version = {ph} AND latitude IS NOT NULL AND longitude IS NOT NULL"
            + (f" AND {where}" if where else ""))
    limit = min(int(c.get("map", {}).get("max_points", 5000)), c["limits"]["export_max_rows"])
    cols = ["occurrence_id", "species_id", "reported_name", "accepted_name",
            "taxon_group", "family", "country", "admin1", "admin2", "region",
            "year", "conservation_code", "conservation_status_raw", "latitude",
            "longitude", "altitude_m", "reference_code", "source_sheet",
            "source_row", "provenance_note"]
    rows = rows_as_dicts(conn.execute(
        f"SELECT {', '.join(cols)} FROM {occ} WHERE {base} "
        "ORDER BY taxon_group, COALESCE(accepted_name, reported_name) "
        f"LIMIT {ph}", (version, *params, limit),
    ))
    total = conn.execute(f"SELECT COUNT(*) FROM {occ} WHERE {base}",
                         (version, *params)).fetchone()[0]
    by_group = {}
    for r in rows:
        entry = by_group.setdefault(r["taxon_group"], {"group": r["taxon_group"], "count": 0})
        entry["count"] += 1
    bounds = None
    if rows:
        bounds = {
            "south": min(r["latitude"] for r in rows),
            "west": min(r["longitude"] for r in rows),
            "north": max(r["latitude"] for r in rows),
            "east": max(r["longitude"] for r in rows),
        }
    return {"report_version": version, "total": total, "returned": len(rows),
            "truncated": total > len(rows), "by_group": sorted(by_group.values(),
            key=lambda x: -x["count"]), "bounds": bounds, "points": rows}


def export_rows(conn, cfg: dict | None = None, *, filters: dict | None = None,
                limit: int | None = None) -> list[dict]:
    c = cfg or CONFIG
    version = current_version(conn, c)
    ph = _ph(c)
    occ = t("r", "report_occurrence", c)
    where, params = _where(filters or {}, c)
    sql_where = f"report_version = {ph}" + (f" AND {where}" if where else "")
    limit = min(int(limit or c["limits"]["export_max_rows"]), c["limits"]["export_max_rows"])
    return rows_as_dicts(conn.execute(
        f"SELECT * FROM {occ} WHERE {sql_where} ORDER BY taxon_group, source_sheet, source_row "
        f"LIMIT {ph}", (version, *params, limit),
    ))


def species_gallery(conn, cfg: dict | None = None, *, q: str = "", group: str = "",
                    country: str = "", status: str = "", sort: str = "records",
                    limit: int = 24, offset: int = 0) -> dict:
    """Species-level curated cards derived strictly from the published reporting snapshot."""
    c = cfg or CONFIG
    version = current_version(conn, c)
    if not version:
        return {"report_version": None, "items": [], "count": 0, "total": 0,
                "limit": 24, "offset": 0}
    ph = _ph(c)
    limit = max(1, min(int(limit), 100))
    offset = max(0, int(offset))
    species = rows_as_dicts(conn.execute(
        f"SELECT * FROM {t('r','report_species',c)} WHERE report_version = {ph}", (version,)
    ))
    occs = rows_as_dicts(conn.execute(
        "SELECT species_id, country, admin1, admin2, conservation_code, latitude, longitude, "
        "reference_code, source_sheet, year FROM "
        f"{t('r','report_occurrence',c)} WHERE report_version = {ph}", (version,)
    ))
    agg: dict[str, dict] = {}
    for o in occs:
        a = agg.setdefault(o["species_id"], {
            "countries": set(), "admin1s": set(), "statuses": set(), "references": set(),
            "sheets": set(), "mapped": 0, "years": [],
        })
        if o["country"]:
            a["countries"].add(o["country"])
        if o["admin1"]:
            a["admin1s"].add(o["admin1"])
        if o["conservation_code"]:
            a["statuses"].add(o["conservation_code"])
        if o["reference_code"]:
            a["references"].add(o["reference_code"])
        if o["source_sheet"]:
            a["sheets"].add(o["source_sheet"])
        if o["latitude"] is not None and o["longitude"] is not None:
            a["mapped"] += 1
        if o["year"]:
            a["years"].append(o["year"])

    items = []
    needle = q.strip().lower()
    for s in species:
        a = agg.get(s["species_id"], {})
        name = s["accepted_name"] or s["reported_name"]
        if needle and not any(needle in str(s.get(k) or "").lower() for k in (
                "reported_name", "accepted_name", "family", "common_name_en",
                "common_name_hi", "taxon_group")):
            continue
        if group and s["taxon_group"] != group:
            continue
        if country and country not in a.get("countries", set()):
            continue
        statuses = a.get("statuses", set())
        if status and status not in statuses:
            continue
        items.append({
            "species_id": s["species_id"],
            "display_name": name,
            "reported_name": s["reported_name"],
            "accepted_name": s["accepted_name"],
            "author": s["author"],
            "common_name_en": s["common_name_en"],
            "common_name_hi": s["common_name_hi"],
            "vernacular_name": s["vernacular_name"],
            "taxon_group": s["taxon_group"],
            "family": s["family"],
            "occurrence_count": s["occurrence_count"],
            "conservation_code": sorted(statuses)[0] if statuses else None,
            "countries": sorted(a.get("countries", set())),
            "admin1s": sorted(a.get("admin1s", set())),
            "reference_count": len(a.get("references", set())),
            "mapped_count": a.get("mapped", 0),
            "year_min": min(a["years"]) if a.get("years") else None,
            "year_max": max(a["years"]) if a.get("years") else None,
            "provenance": "provided_dataset",
        })
    if sort == "name":
        items.sort(key=lambda x: (x["display_name"].lower(), x["taxon_group"]))
    elif sort == "group":
        items.sort(key=lambda x: (x["taxon_group"], -x["occurrence_count"], x["display_name"].lower()))
    else:
        items.sort(key=lambda x: (-x["occurrence_count"], x["display_name"].lower()))
    total = len(items)
    return {"report_version": version, "total": total,
            "items": items[offset:offset + limit], "count": len(items[offset:offset + limit]),
            "limit": limit, "offset": offset}
