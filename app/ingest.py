"""Idempotent ingestion: raw artifact layer -> canonical quality -> reporting snapshot."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import shutil
from collections import Counter, defaultdict
from pathlib import Path

import openpyxl
import yaml
from openpyxl.utils import get_column_letter

from . import db
from .db import audit
from .config import CONFIG, ROOT, data_path, t
from .dq import DQEngine, utc_now, validate_headers
from .transforms import (GeoResolver, clean_text, normalize_rank, normalize_status,
                         parse_coordinate, parse_elevation, parse_number, parse_year)


def _ph(cfg: dict) -> str:
    return "%s" if cfg["db"]["backend"].lower() == "postgresql" else "?"


def _bool_val(v, cfg: dict):
    return bool(v) if cfg["db"]["backend"].lower() == "postgresql" else int(bool(v))


def _col_index(letters: str) -> int:
    n = 0
    for ch in letters.upper():
        if ch.isalpha():
            n = n * 26 + ord(ch) - 64
        else:
            break
    return n


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _digest(*parts) -> str:
    return hashlib.sha256("|".join("" if p is None else str(p) for p in parts).encode("utf-8")).hexdigest()[:24]


def _load_yaml(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def load_geo_master_rows(cfg: dict) -> list[dict]:
    """Read high-confidence tuples from the scientist-validation workbook."""
    path = ROOT / cfg["data"]["geo_master_workbook"]
    if not path.exists():
        return []
    wb = openpyxl.load_workbook(path, data_only=True)
    ws = wb["Geo_Master"]
    headers = [clean_text(c.value)[0] or "" for c in ws[1]]
    out = []
    for row in ws.iter_rows(min_row=2, values_only=True):
        d = {h: clean_text(v)[0] for h, v in zip(headers, row)}
        d["confidence"] = d.get("Boundary_Confidence") or ""
        d["country"] = "" if d.get("Country") == "(missing)" else d.get("Country")
        d["admin1"] = "" if d.get("State / UT / Province") == "(missing)" else d.get("State / UT / Province")
        d["admin2"] = d.get("District")
        out.append(d)
    return out


def seed_masters(conn, cfg: dict, definitions: dict, geo_rows: list[dict]):
    ph = _ph(cfg)
    mt = definitions["master_tables"]

    def upsert(table: str, key_cols: list[str], data: dict):
        cols = list(data.keys())
        vals = [data[c] for c in cols]
        updates = ", ".join(f"{c}={ph}" for c in cols if c not in key_cols)
        if updates:
            sql = (f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join([ph]*len(cols))}) "
                   f"ON CONFLICT ({', '.join(key_cols)}) DO UPDATE SET {updates}")
            conn.execute(sql, vals + [data[c] for c in cols if c not in key_cols])
        else:
            sql = (f"INSERT OR IGNORE INTO {table} ({', '.join(cols)}) "
                   f"VALUES ({', '.join([ph]*len(cols))})") if ph == "?" else (
                   f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join([ph]*len(cols))}) "
                   "ON CONFLICT DO NOTHING")
            conn.execute(sql, vals)

    for c in mt["geo_country"]:
        upsert(t("q", "geo_country", cfg), ["code"],
               {"code": c["code"], "name": c["name"], "in_scope": _bool_val(c["in_scope"], cfg),
                "valid_from": definitions["effective_date"]})

    country_id = {r["name"]: r["country_id"] for r in db.rows_as_dicts(conn.execute(f"SELECT * FROM {t('q','geo_country',cfg)}"))}
    for a in mt["geo_admin1"]:
        upsert(t("q", "geo_admin1", cfg), ["country_id", "name"],
               {"country_id": country_id[a["country"]], "name": a["name"],
                "admin1_type": a["type"], "aliases": json.dumps(a.get("aliases", []), ensure_ascii=False),
                "valid_from": definitions["effective_date"]})

    admin1_rows = db.rows_as_dicts(conn.execute(f"SELECT * FROM {t('q','geo_admin1',cfg)}"))
    admin1_id = {(r["country_id"], r["name"]): r["admin1_id"] for r in admin1_rows}
    admin1_by_name = defaultdict(list)
    for r in admin1_rows:
        admin1_by_name[r["name"].lower()].append((r["country_id"], r["admin1_id"]))

    # Seed proposed district master from Geo_Master high-confidence rows.
    for row in geo_rows:
        cname, a1name, a2name = row.get("country"), row.get("admin1"), row.get("admin2")
        if not (cname and a1name and a2name) or not (row.get("confidence") or "").startswith("High"):
            continue
        cid = country_id.get(cname)
        candidates = admin1_by_name.get(a1name.lower(), [])
        aid = next((x[1] for x in candidates if x[0] == cid), None)
        if aid is None:
            continue
        aliases = mt["geo_admin2_aliases"].get(a2name, [])
        upsert(t("q", "geo_admin2", cfg), ["admin1_id", "name"],
               {"admin1_id": aid, "name": a2name, "aliases": json.dumps(aliases, ensure_ascii=False),
                "confidence": row.get("confidence"),
                "validation_status": row.get("Validation_Status") or "Draft – for scientist review",
                "clarification_ids": row.get("Clarification_ID") or ""})

    for g in mt["taxon_group"]:
        upsert(t("q", "taxon_group", cfg), ["code"],
               {"code": g["code"], "name": g["name"], "flora_fauna": g["flora_fauna"]})
    for r in mt["taxon_rank"]:
        upsert(t("q", "taxon_rank", cfg), ["canonical_rank"],
               {"canonical_rank": r["canonical_rank"], "aliases": json.dumps(r["aliases"], ensure_ascii=False)})
    for s in mt["conservation_status"]:
        upsert(t("q", "conservation_status", cfg), ["code"],
               {"code": s["code"], "label": s["label"], "patterns": json.dumps(s["patterns"], ensure_ascii=False)})
    for d in mt["discipline"]:
        upsert(t("q", "discipline", cfg), ["name"], {"name": d})


def _write_raw_layer(cfg: dict, batch_id: str, workbook: Path, rows_by_sheet: dict,
                      config_versions: dict) -> Path:
    raw_dir = ROOT / cfg["data"]["raw_dir"] / "batches" / batch_id
    raw_dir.mkdir(parents=True, exist_ok=True)
    source_copy = raw_dir / "source.xlsx"
    if not source_copy.exists():
        shutil.copy2(workbook, source_copy)
    manifest = {
        "batch_id": batch_id,
        "source_file": str(workbook.relative_to(ROOT)),
        "source_sha256": _sha256_file(workbook),
        "raw_copy": str(source_copy.relative_to(ROOT)),
        "generated_at": utc_now(),
        "config_versions": config_versions,
        "sheets": {s: len(rs) for s, rs in rows_by_sheet.items()},
        "total_rows": sum(len(rs) for rs in rows_by_sheet.values()),
        "storage": "file_artifact_store (Phase 1); interface compatible with MongoDB + S3/MinIO",
    }
    (raw_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    with (raw_dir / "rows.jsonl").open("w", encoding="utf-8") as fh:
        for sheet, sheet_rows in rows_by_sheet.items():
            for rec in sheet_rows:
                fh.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
    return raw_dir


def _delete_batch(conn, cfg: dict, batch_id: str):
    ph = _ph(cfg)
    occ_table = t("q", "occurrence", cfg)
    conn.execute(
        f"DELETE FROM {t('q','occurrence_attribute',cfg)} WHERE occurrence_id IN "
        f"(SELECT occurrence_id FROM {occ_table} WHERE batch_id = {ph})", (batch_id,)
    )
    for prefix, table in [
        ("q", "dq_issue"), ("q", "dq_run"),
        ("q", "raw_row_ref"),
        ("r", "report_occurrence_attribute"), ("r", "report_dq_issue"),
        ("r", "report_occurrence"), ("r", "report_species"),
        ("r", "report_snapshot"), ("q", "occurrence"), ("q", "ingestion_batch"),
    ]:
        key = "report_version" if prefix == "r" else "batch_id"
        conn.execute(f"DELETE FROM {t(prefix, table, cfg)} WHERE {key} = {ph}", (batch_id,))

def run_ingest(cfg: dict | None = None, conn=None, verbose: bool = True) -> dict:
    """Ingest the configured workbook idempotently and publish a reporting snapshot."""
    cfg = cfg or CONFIG
    owns_conn = conn is None
    if owns_conn:
        conn = db.connect(cfg)
    try:
        db.init_db(conn, cfg)
        db.ensure_roles(conn, cfg)

        workbook = ROOT / cfg["data"]["workbook"]
        source_sha = _sha256_file(workbook)
        batch_id = "B-" + source_sha[:12]
        report_version = batch_id

        mappings_doc = _load_yaml(ROOT / cfg["data"]["mappings"])
        definitions = _load_yaml(ROOT / cfg["data"]["definitions"])
        rules_doc = _load_yaml(ROOT / cfg["data"]["rules"])
        config_versions = {
            "mappings": mappings_doc["version"],
            "definitions": definitions["version"],
            "rules": rules_doc["version"],
        }

        dq = DQEngine(conn, cfg, rules_doc)
        geo = GeoResolver(definitions, load_geo_master_rows(cfg))
        dq_report = {"batch_id": batch_id, "source_sha256": source_sha,
                     "rule_version": rules_doc["version"], "config_versions": config_versions}
        ph = _ph(cfg)

        _delete_batch(conn, cfg, batch_id)
        seed_masters(conn, cfg, definitions, load_geo_master_rows(cfg))

        conn.execute(
            f"INSERT INTO {t('q','ingestion_batch',cfg)} "
            "(batch_id, source_file, source_sha256, config_version, rules_version, raw_dir, "
            "started_at, status, operator) VALUES (" + ",".join([ph]*9) + ")",
            (batch_id, cfg["data"]["workbook"], source_sha, json.dumps(config_versions),
             rules_doc["version"], str(ROOT / cfg["data"]["raw_dir"] / "batches" / batch_id),
             utc_now(), "RUNNING", "prototype-ingest"),
        )

        wb = openpyxl.load_workbook(workbook, data_only=True)
        raw_by_sheet: dict[str, list[dict]] = {}
        records: list[dict] = []
        total_rows = 0
        reported_rows = 0

        for sheet_name, mapping in mappings_doc["sheets"].items():
            if sheet_name not in wb.sheetnames:
                dq.add("DQ-015", source_sheet=sheet_name, observed_value=None,
                       message=f"Mapped sheet {sheet_name!r} missing from workbook", clarification="CL-008")
                dq.aborted_sheets.append(sheet_name)
                continue
            ws = wb[sheet_name]
            headers = [clean_text(c.value)[0] or "" for c in ws[1]]
            drift = validate_headers(sheet_name, headers, mapping)
            if drift:
                for issue in drift:
                    dq.add("DQ-015", source_sheet=sheet_name, field=issue["field"],
                           observed_value=issue["observed_value"], message=issue["message"],
                           clarification=issue["clarification"])
                dq.aborted_sheets.append(sheet_name)
                if verbose:
                    print(f"[INGEST] ABORT {sheet_name}: header drift {drift}")
                continue

            mapped_cols = set(mapping["fields"].values()) | set(mapping.get("attributes", {}).keys())
            sheet_raw_rows = []

            for row_num, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
                values = {get_column_letter(i): (str(v) if v is not None else None)
                          for i, v in enumerate(row, start=1)}
                if not any(clean_text(v)[0] for v in values.values()):
                    continue
                total_rows += 1
                raw_hash = _digest(batch_id, sheet_name, row_num, json.dumps(values, sort_keys=True, ensure_ascii=False))
                sheet_raw_rows.append({
                    "batch_id": batch_id, "sheet": sheet_name, "row": row_num,
                    "headers": headers, "values": values, "raw_payload_hash": raw_hash,
                })

                rec = _map_row(sheet_name, mapping, headers, values, row_num, batch_id,
                               raw_hash, definitions, geo, dq, cfg)
                records.append(rec)

            raw_by_sheet[sheet_name] = sheet_raw_rows

        # Duplicate detection across the batch (DQ-009)
        groups = defaultdict(list)
        for rec in records:
            key = (rec["accepted_name"] or rec["reported_name"], rec["admin2"],
                   rec["year"], rec["reference_code"])
            if all(key):
                groups[key].append(rec)
        for key, items in groups.items():
            if len(items) > 1:
                for rec in items:
                    dq.add("DQ-009", occurrence_id=rec["occurrence_id"],
                           source_sheet=rec["source_sheet"], source_row=rec["source_row"],
                           field="accepted_name", observed_value=key[0],
                           message=f"Duplicate (name, district, year, reference) group of {len(items)} rows")

        # Deduplicate informational issues by (rule, sheet, field, observed_value)
        seen_info = set()
        deduped = []
        for issue in dq.issues:
            rule = dq.rules[issue["rule_id"]]
            if rule["severity"] == "info" and issue["rule_id"] != "DQ-011":
                key = (issue["rule_id"], issue["source_sheet"], issue["field"], issue["observed_value"])
                if key in seen_info:
                    continue
                seen_info.add(key)
            deduped.append(issue)
        dq.issues = deduped

        # Write raw data layer
        raw_dir = _write_raw_layer(cfg, batch_id, workbook, raw_by_sheet, config_versions)
        raw_json_path = str((raw_dir / "rows.jsonl").relative_to(ROOT))

        # Load quality layer
        group_ids = {r["name"]: r["group_id"] for r in db.rows_as_dicts(conn.execute(f"SELECT * FROM {t('q','taxon_group',cfg)}"))}
        for rec in records:
            error = any(dq.rules[i["rule_id"]]["severity"] == "error" and i["occurrence_id"] == rec["occurrence_id"]
                        for i in dq.issues)
            rec["validation_status"] = "QUALITY_EXCLUDED" if error else "QUALITY_APPROVED"
            if error:
                continue
            conn.execute(
                f"INSERT OR IGNORE INTO {t('q','publication',cfg)} (reference_code, source_type) "
                f"VALUES ({ph},'publication_as_cited')", (rec["reference_code"],)
            ) if ph == "?" else conn.execute(
                f"INSERT INTO {t('q','publication',cfg)} (reference_code, source_type) "
                f"VALUES ({ph},'publication_as_cited') ON CONFLICT (reference_code) DO NOTHING",
                (rec["reference_code"],),
            )
            conn.execute(
                f"INSERT INTO {t('q','species',cfg)} "
                "(species_id, group_id, reported_name, accepted_name, author, rank, family, genus, "
                "class_name, order_name, phylum, kingdom, synonyms, common_name_en, common_name_hi, "
                "vernacular_name, created_at, updated_at) VALUES (" + ",".join([ph]*18) + ") "
                + ("ON CONFLICT (species_id) DO UPDATE SET updated_at=excluded.updated_at" if ph == "%s"
                   else "ON CONFLICT (species_id) DO UPDATE SET updated_at=excluded.updated_at"),
                (rec["species_id"], group_ids[rec["taxon_group"]], rec["reported_name"],
                 rec["accepted_name"], rec["author"], rec["rank"], rec["family"], rec["genus"],
                 rec["class_name"], rec["order_name"], rec["phylum"], rec["kingdom"],
                 rec["synonyms"], rec["common_name_en"], rec["common_name_hi"],
                 rec["vernacular_name"], utc_now(), utc_now()),
            )
            occ_cols = [
                "occurrence_id", "species_id", "batch_id", "source_sheet", "source_row",
                "reference_code", "year", "country", "admin1", "admin2", "region",
                "in_himalayan_scope", "protected_area", "location", "altitude_m",
                "lower_elevation_m", "upper_elevation_m", "latitude", "longitude",
                "latitude_raw", "longitude_raw", "conservation_code",
                "conservation_status_raw", "population_trend", "cites_category", "wpa1972",
                "habitat", "life_form", "uses", "remarks", "methodology", "results",
                "recommendation", "endemic_alien", "distribution_note", "raw_payload_hash",
                "validation_status", "provenance_note",
            ]
            conn.execute(
                f"INSERT INTO {t('q','occurrence',cfg)} ({', '.join(occ_cols)}) "
                f"VALUES ({', '.join([ph]*len(occ_cols))})",
                [rec[c] for c in occ_cols],
            )
            conn.execute(
                f"INSERT INTO {t('q','raw_row_ref',cfg)} "
                "(occurrence_id, batch_id, source_sheet, source_row, raw_payload_hash, raw_json_path) "
                f"VALUES ({','.join([ph]*6)})",
                (rec["occurrence_id"], batch_id, rec["source_sheet"], rec["source_row"],
                 rec["raw_payload_hash"], raw_json_path),
            )
            for key, val in rec["attributes"].items():
                conn.execute(
                    f"INSERT INTO {t('q','occurrence_attribute',cfg)} "
                    f"(occurrence_id, attribute_key, attribute_value) VALUES ({','.join([ph]*3)})",
                    (rec["occurrence_id"], key, val),
                )
            reported_rows += 1

        dq.persist(batch_id, total_rows)
        counts = dq.counts()

        # Publish immutable reporting snapshot
        conn.execute(
            f"INSERT INTO {t('r','report_snapshot',cfg)} "
            "(report_version, batch_id, published_at, published_by, record_count, "
            "dq_warning_count, dq_error_count, notes) VALUES (" + ",".join([ph]*8) + ")",
            (report_version, batch_id, utc_now(), "prototype-publisher", reported_rows,
             counts["warning"], counts["error"],
             "source_as_published_unverified; pending scientist validation CL-001..CL-020"),
        )
        occ_cols = ["occurrence_id", "species_id", "reported_name", "accepted_name", "author",
                    "taxon_group", "rank", "family", "genus", "country", "admin1", "admin2",
                    "region", "in_himalayan_scope", "year", "conservation_code",
                    "conservation_status_raw", "altitude_m", "lower_elevation_m",
                    "upper_elevation_m", "latitude", "longitude", "protected_area",
                    "location", "distribution_note", "habitat", "life_form", "uses",
                    "remarks", "reference_code", "source_sheet", "source_row", "provenance_note"]
        occ_select = ["o.occurrence_id", "o.species_id", "s.reported_name", "s.accepted_name",
                      "s.author", "g.name", "s.rank", "s.family", "s.genus", "o.country",
                      "o.admin1", "o.admin2", "o.region", "o.in_himalayan_scope", "o.year",
                      "o.conservation_code", "o.conservation_status_raw", "o.altitude_m",
                      "o.lower_elevation_m", "o.upper_elevation_m", "o.latitude", "o.longitude",
                      "o.protected_area", "o.location", "o.distribution_note", "o.habitat",
                      "o.life_form", "o.uses", "o.remarks", "o.reference_code",
                      "o.source_sheet", "o.source_row", "o.provenance_note"]
        conn.execute(
            f"INSERT INTO {t('r','report_occurrence',cfg)} (report_version, {', '.join(occ_cols)}) "
            f"SELECT {ph}, {', '.join(occ_select)} "
            f"FROM {t('q','occurrence',cfg)} o "
            f"JOIN {t('q','species',cfg)} s ON o.species_id = s.species_id "
            f"JOIN {t('q','taxon_group',cfg)} g ON s.group_id = g.group_id "
            f"WHERE o.batch_id = {ph} AND o.validation_status = 'QUALITY_APPROVED'",
            (report_version, batch_id),
        )
        sp_cols = ["species_id", "taxon_group", "reported_name", "accepted_name", "author",
                   "rank", "family", "genus", "synonyms", "common_name_en",
                   "common_name_hi", "vernacular_name"]
        sp_select = ["s.species_id", "g.name", "s.reported_name", "s.accepted_name", "s.author",
                     "s.rank", "s.family", "s.genus", "s.synonyms", "s.common_name_en",
                     "s.common_name_hi", "s.vernacular_name"]
        conn.execute(
            f"INSERT INTO {t('r','report_species',cfg)} (report_version, {', '.join(sp_cols)}, occurrence_count) "
            f"SELECT {ph}, {', '.join(sp_select)}, COUNT(*) "
            f"FROM {t('q','occurrence',cfg)} o JOIN {t('q','species',cfg)} s "
            "ON o.species_id = s.species_id "
            f"JOIN {t('q','taxon_group',cfg)} g ON s.group_id = g.group_id "
            f"WHERE o.batch_id = {ph} AND o.validation_status='QUALITY_APPROVED' "
            f"GROUP BY {', '.join(sp_select)}",
            (report_version, batch_id),
        )
        conn.execute(
            f"INSERT INTO {t('r','report_occurrence_attribute',cfg)} "
            "(report_version, occurrence_id, attribute_key, attribute_value) "
            f"SELECT {ph}, a.occurrence_id, a.attribute_key, a.attribute_value "
            f"FROM {t('q','occurrence_attribute',cfg)} a JOIN {t('q','occurrence',cfg)} o "
            "ON a.occurrence_id = o.occurrence_id "
            f"WHERE o.batch_id = {ph} AND o.validation_status='QUALITY_APPROVED'",
            (report_version, batch_id),
        )
        conn.execute(
            f"INSERT INTO {t('r','report_dq_issue',cfg)} "
            "(report_version, issue_id, rule_id, severity, occurrence_id, source_sheet, "
            "source_row, field, observed_value, message, clarification_id, created_at) "
            f"SELECT {ph}, issue_id, d.rule_id, r.severity, occurrence_id, source_sheet, "
            "source_row, field, observed_value, d.message, clarification_id, d.created_at "
            f"FROM {t('q','dq_issue',cfg)} d JOIN {t('q','dq_rule',cfg)} r ON d.rule_id = r.rule_id "
            f"WHERE d.batch_id = {ph}",
            (report_version, batch_id),
        )
        conn.execute(
            f"UPDATE {t('q','ingestion_batch',cfg)} SET finished_at={ph}, total_rows={ph}, "
            f"reported_rows={ph}, dq_issue_count={ph}, status='PUBLISHED' WHERE batch_id={ph}",
            (utc_now(), total_rows, reported_rows, counts["total"], batch_id),
        )
        audit(conn, cfg, actor="prototype-ingest", action="INGEST_AND_PUBLISH",
              entity_type="report_snapshot", entity_id=report_version,
              correlation_id=batch_id,
              after={"total_rows": total_rows, "reported_rows": reported_rows, "dq": counts})
        conn.commit()

        usability = {
            "with_country": sum(1 for r in records if r["country"]),
            "with_admin1": sum(1 for r in records if r["admin1"]),
            "with_admin2": sum(1 for r in records if r["admin2"]),
            "with_coordinates": sum(1 for r in records if r["latitude"] is not None and r["longitude"] is not None),
            "with_elevation": sum(1 for r in records if any(r[k] is not None for k in
                                  ("altitude_m", "lower_elevation_m", "upper_elevation_m"))),
            "with_conservation_code": sum(1 for r in records if r["conservation_code"]
                                          and r["conservation_code"] != "UNPARSED"),
            "with_reference": sum(1 for r in records if r["reference_code"]),
        }
        report = {
            **dq_report, "finished_at": utc_now(), "total_rows": total_rows,
            "reported_rows": reported_rows, "aborted_sheets": dq.aborted_sheets,
            "dq_counts": counts, "by_rule": dq.by_rule(),
            "unmapped_columns": dq.unmapped_columns(), "usability": usability,
            "top_issues": dq.issues[:200],
        }
        (raw_dir / "dq_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        if verbose:
            print(f"[INGEST] batch={batch_id} rows={total_rows} reported={reported_rows} "
                  f"dq={counts} usability={usability}")
            print(f"[INGEST] raw layer: {raw_dir}")
        return report
    finally:
        if owns_conn:
            conn.close()


def _map_row(sheet_name, mapping, headers, values, row_num, batch_id, raw_hash,
             definitions, geo: GeoResolver, dq: DQEngine, cfg: dict) -> dict:
    ctx = {"source_sheet": sheet_name, "source_row": row_num}
    rec = {field: None for field in [
        "year", "discipline", "reported_name", "accepted_name", "author", "synonyms",
        "rank", "kingdom", "phylum", "class_name", "order_name", "family", "genus",
        "species_epithet", "common_name_en", "common_name_hi", "vernacular_name",
        "country_raw", "admin1_raw", "region_raw", "admin2_raw", "protected_area",
        "location", "distribution_note", "altitude_m", "lower_elevation_m",
        "upper_elevation_m", "latitude_raw", "longitude_raw",
        "conservation_status_raw", "population_trend", "cites_category", "wpa1972",
        "habitat", "life_form", "uses", "remarks", "methodology", "results",
        "recommendation", "endemic_alien",
    ]}
    rec.update({
        "source_sheet": sheet_name, "source_row": row_num, "taxon_group": mapping["taxon_group"],
        "batch_id": batch_id, "raw_payload_hash": raw_hash,
        "occurrence_id": _digest(batch_id, sheet_name, row_num),
        "reference_code": None, "country": None, "admin1": None, "admin2": None,
        "region": None, "in_himalayan_scope": False, "latitude": None, "longitude": None,
        "conservation_code": None, "validation_status": "QUALITY_PENDING",
        "provenance_note": "source_as_published_unverified", "attributes": {},
    })
    used_cols = set()
    repaired = False

    for field, col in mapping["fields"].items():
        cols = [col] if isinstance(col, str) else col
        val = None
        raw_seen = None
        for c in cols:
            raw_seen = values.get(c)
            v, cell_repaired = clean_text(raw_seen)
            repaired = repaired or cell_repaired
            if v is not None:
                val = v
                break
        used_cols.update(cols)
        if field == "year":
            rec["year"] = parse_year(val)
            if val and rec["year"] is None:
                dq.add("DQ-007", occurrence_id=rec["occurrence_id"], field=field,
                       observed_value=val, message="Year is outside 1700..current+1", **ctx)
            elif val is None and raw_seen is not None and str(raw_seen).strip():
                dq.add("DQ-007", occurrence_id=rec["occurrence_id"], field=field,
                       observed_value=str(raw_seen),
                       message="Year placeholder (#N/A or null token); year nulled", **ctx)
        elif field in ("altitude_m", "lower_elevation_m", "upper_elevation_m"):
            num, note = parse_elevation(val)
            rec[field] = num
            if note == "implausible":
                dq.add("DQ-014", occurrence_id=rec["occurrence_id"], field=field,
                       observed_value=val, message="Elevation outside 0..9000 m; nulled", **ctx)
            elif note == "unparsed" and val:
                dq.add("DQ-005", occurrence_id=rec["occurrence_id"], field=field,
                       observed_value=val, message="Elevation text not numeric", **ctx)
        elif field == "latitude_raw":
            rec["latitude_raw"] = val
            rec["latitude"], note = parse_coordinate(val, "lat")
            if note in ("out_of_range", "unparsed") and val:
                dq.add("DQ-004", occurrence_id=rec["occurrence_id"], field=field,
                       observed_value=val, message=f"Latitude {note}; nulled", clarification="CL-017", **ctx)
        elif field == "longitude_raw":
            rec["longitude_raw"] = val
            rec["longitude"], note = parse_coordinate(val, "lon")
            if note in ("out_of_range", "unparsed") and val:
                dq.add("DQ-004", occurrence_id=rec["occurrence_id"], field=field,
                       observed_value=val, message=f"Longitude {note}; nulled", clarification="CL-017", **ctx)
        else:
            cleaned, was_repaired = clean_text(val)
            repaired = repaired or was_repaired
            rec[field] = cleaned
            if field == "conservation_status_raw" and cleaned:
                rec["conservation_code"] = normalize_status(cleaned, definitions)
                if rec["conservation_code"] == "UNPARSED":
                    dq.add("DQ-006", occurrence_id=rec["occurrence_id"], field=field,
                           observed_value=cleaned, message="Conservation status not mapped to controlled code",
                           clarification="CL-015", **ctx)
            elif field == "rank" and cleaned:
                rec["rank"] = normalize_rank(cleaned, definitions)
            elif field == "reference_code" and cleaned:
                rec["reference_code"] = cleaned

    if repaired:
        dq.add("DQ-010", occurrence_id=rec["occurrence_id"], field="text",
               observed_value=rec.get("reported_name") or rec.get("accepted_name"),
               message="Encoding artifact repaired (mojibake/NBSP/escape); raw value preserved",
               clarification="CL-010", **ctx)

    # Explicit sheet-specific attributes
    for col, key in mapping.get("attributes", {}).items():
        val, attr_repaired = clean_text(values.get(col))
        repaired = repaired or attr_repaired
        used_cols.add(col)
        if val is not None:
            rec["attributes"][key] = val

    # Capture all remaining populated columns (no silent loss)
    for col, raw_val in values.items():
        if col in used_cols:
            continue
        header = clean_text(headers[int(_col_index(col)) - 1] if _col_index(col) <= len(headers) else None)[0]
        val, attr_repaired = clean_text(raw_val)
        repaired = repaired or attr_repaired
        if val is None:
            continue
        header_label = header or "(blank header)"
        rec["attributes"][f"unmapped::{col}::{header_label}"] = val
        dq.add("DQ-011", field=col, observed_value=header_label,
               message=f"Unmapped populated column in {sheet_name}; value stored in occurrence_attribute",
               clarification="CL-008", **ctx)

    # Core DQ checks
    name = rec["accepted_name"] or rec["reported_name"]
    if not name:
        dq.add("DQ-001", occurrence_id=rec["occurrence_id"], field="reported_name",
               observed_value=None, message="Missing species name; excluded from reporting", **ctx)
    if not rec["reference_code"]:
        dq.add("DQ-008", occurrence_id=rec["occurrence_id"], field="reference_code",
               observed_value=None, message="Missing publication/reference ID", clarification="CL-019", **ctx)
    if (rec["latitude"] is None) != (rec["longitude"] is None):
        rec["latitude"] = rec["longitude"] = None
        dq.add("DQ-004", occurrence_id=rec["occurrence_id"], field="coordinates",
               observed_value=f"{rec['latitude_raw']} / {rec['longitude_raw']}",
               message="Incomplete coordinate pair; nulled", clarification="CL-017", **ctx)
    lo, hi = rec["lower_elevation_m"], rec["upper_elevation_m"]
    if lo is not None and hi is not None and lo > hi:
        dq.add("DQ-005", occurrence_id=rec["occurrence_id"], field="elevation",
               observed_value=f"{lo}-{hi}", message="Lower elevation exceeds upper elevation",
               clarification="CL-016", **ctx)

    geo_res = geo.resolve(country_raw=rec["country_raw"], admin1_raw=rec["admin1_raw"],
                          admin2_raw=rec["admin2_raw"], region_raw=rec["region_raw"],
                          sheet=sheet_name, reference_code=rec["reference_code"])
    rec["country"] = geo_res["country"]
    rec["admin1"] = geo_res["admin1"]
    rec["admin2"] = geo_res["admin2"]
    rec["region"] = geo_res["region"]
    rec["in_himalayan_scope"] = _bool_val(geo_res["in_himalayan_scope"], cfg)
    for note in geo_res["notes"]:
        dq.add_issue(note, occurrence_id=rec["occurrence_id"], **ctx)

    rec["species_id"] = _digest(sheet_name, rec["accepted_name"] or rec["reported_name"],
                                rec["author"])
    return rec


if __name__ == "__main__":
    run_ingest()
