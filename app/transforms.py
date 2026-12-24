"""Deterministic normalization and canonicalization helpers (no network/AI)."""
from __future__ import annotations

import datetime as dt
import re
import unicodedata

NULL_TOKENS = {"", "#n/a", "#na", "na", "n/a", "none", "null", "-", "--", "nan"}
MOJIBAKE_FIXES = [
    ("â€™", "'"), ("â€“", "-"), ("â€”", "-"), ("â€œ", '"'), ("â€\x9d", '"'),
    ("Ã©", "é"), ("Ã¨", "è"), ("Ã¡", "á"), ("Ã±", "ñ"), ("Ã¼", "ü"),
    ("Â ", " "), ("Â°", "°"), ("_x0002_", ""), ("_x000d_", ""),
]
_RANGE_SPLIT = re.compile(r"\s*(?:\bto\b|–|—|\s-\s)\s*", re.I)
_NUM = re.compile(r"[-+]?\d[\d,]*(?:\.\d+)?")
_DMS = re.compile(r"^\s*([-+]?\d+)\s*°\s*(\d+(?:\.\d+)?)?\s*['′]?\s*(\d+(?:\.\d+)?)?\s*[\"″]?\s*$")


def clean_text(value) -> tuple[str | None, bool]:
    """Return (cleaned_text_or_None, repaired_flag)."""
    if value is None:
        return None, False
    s = str(value)
    original = s
    s = s.replace("\xa0", " ").replace("\u200b", "")
    for bad, good in MOJIBAKE_FIXES:
        if bad in s:
            s = s.replace(bad, good)
    # General UTF-8-as-cp1252 repair for residual sequences such as 'QuÃ©l.'
    if "Ã" in s or "Â" in s:
        try:
            s = s.encode("cp1252").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    s = unicodedata.normalize("NFC", s)
    s = re.sub(r"\s+", " ", s).strip()
    repaired = s != original
    if s.lower() in NULL_TOKENS:
        return None, repaired
    return s, repaired


def parse_number(value) -> float | None:
    s, _ = clean_text(value)
    if s is None:
        return None
    s = re.sub(r"(?i)\b(upto|up to|approx\.?|about|below|above|less than|approximately)\b", "", s)
    m = _NUM.search(s)
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", ""))
    except ValueError:
        return None


def parse_elevation(value) -> tuple[float | None, str | None]:
    """Return (metres, note) where note may be 'implausible' or 'unparsed'."""
    s, _ = clean_text(value)
    if s is None:
        return None, None
    num = parse_number(s)
    if num is None:
        return None, "unparsed"
    if num < 0 or num > 9000:
        return None, "implausible"
    return num, None


def parse_year(value) -> int | None:
    s, _ = clean_text(value)
    if s is None:
        return None
    m = re.search(r"\b(1[7-9]\d{2}|20\d{2})\b", s)
    if not m:
        return None
    year = int(m.group(1))
    max_year = dt.date.today().year + 1
    return year if 1700 <= year <= max_year else None


def parse_coordinate(value, axis: str) -> tuple[float | None, str | None]:
    """Parse decimal degrees, DMS, hemisphere-suffixed and range strings.

    Returns (decimal_degrees_or_None, note) where note is one of
    'range', 'dms', 'out_of_range', 'unparsed'. For ranges the first bound is used
    and the verbatim value remains in latitude_raw/longitude_raw + raw layer.
    """
    s, _ = clean_text(value)
    if s is None:
        return None, None
    note = None
    if _RANGE_SPLIT.search(s) and not s.lower().startswith("up to"):
        s = _RANGE_SPLIT.split(s)[0].strip()
        note = "range"
    compass = re.search(r"(?i)\b([NSEW])\b|([NSEW])\s*$", s)
    hemi = (compass.group(1) or compass.group(2)).upper() if compass else None
    sign = -1 if (axis == "lat" and hemi == "S") or (axis == "lon" and hemi == "W") else 1
    s = re.sub(r"(?i)[NSEW]\s*\.?\s*$", "", s).strip()
    if "°" in s or "'" in s or "′" in s:
        m = _DMS.match(s)
        if m:
            deg = float(m.group(1))
            minutes = float(m.group(2) or 0)
            seconds = float(m.group(3) or 0)
            val = sign * (deg + minutes / 60.0 + seconds / 3600.0)
            note = "dms" if not note else note
        else:
            num = parse_number(s)
            val = sign * num if num is not None else None
    else:
        num = parse_number(s)
        val = sign * num if num is not None else None
    if val is None:
        return None, "unparsed"
    limit = 90.0 if axis == "lat" else 180.0
    if abs(val) > limit:
        return None, "out_of_range"
    return round(val, 6), note


def title_case(s: str) -> str:
    small = {"and", "of", "the", "in"}
    out = []
    for part in re.split(r"(\s+)", s):
        if not part or part.isspace():
            out.append(part)
            continue
        low = part.lower()
        out.append("&" if low == "&" else (low if low in small else low.capitalize()))
    res = "".join(out)
    return res[:1].upper() + res[1:] if res else ""


def normalize_status(raw: str | None, definitions: dict) -> str | None:
    if not raw:
        return None
    low = raw.lower()
    for entry in definitions["master_tables"]["conservation_status"]:
        for pat in entry.get("patterns", []):
            if re.search(pat, low):
                return entry["code"]
    return "UNPARSED"


def normalize_rank(raw: str | None, definitions: dict) -> str | None:
    if not raw:
        return None
    low = raw.strip().lower()
    for entry in definitions["master_tables"]["taxon_rank"]:
        if low == entry["canonical_rank"].lower() or low in [a.lower() for a in entry["aliases"]]:
            return entry["canonical_rank"]
    return title_case(raw)


class GeoResolver:
    """Resolve country/admin1/admin2/region against draft master + aliases."""

    def __init__(self, definitions: dict, geo_master_rows: list[dict] | None = None):
        self.definitions = definitions
        mt = definitions["master_tables"]
        self.countries = {c["name"].lower(): c for c in mt["geo_country"]}
        self.admin1_alias: dict[str, dict] = {}
        for a in mt["geo_admin1"]:
            for name in [a["name"], *a.get("aliases", [])]:
                self.admin1_alias[name.lower()] = a
        self.admin2_alias: dict[tuple[str, str], str] = {}
        for canonical, aliases in mt["geo_admin2_aliases"].items():
            for alias in [canonical, *aliases]:
                self.admin2_alias[("", alias.lower())] = canonical
        self.admin2_by_admin1: dict[tuple[str, str], str] = {}
        self.region_vocab = {r.lower(): r for r in mt["region_vocabulary"]}
        for row in geo_master_rows or []:
            c = (row.get("country") or "").lower()
            s = (row.get("admin1") or "").lower()
            d = (row.get("admin2") or "").lower()
            if c and s and d:
                self.admin2_by_admin1[(s, d)] = row["admin2"]
            if s and d and (row.get("confidence") or "").startswith("High"):
                self.admin2_alias[(s, d)] = row["admin2"]
                self.admin2_alias[("", d)] = row["admin2"]

    def resolve(self, *, country_raw, admin1_raw, admin2_raw, region_raw,
                sheet: str, reference_code: str | None = None) -> dict:
        notes: list[dict] = []
        country = None
        if country_raw:
            c = self.countries.get(country_raw.lower())
            country = c["name"] if c else title_case(country_raw)
            if not c:
                notes.append({"rule": "DQ-002", "field": "country_raw",
                              "value": country_raw, "message": "Country not in scope master",
                              "clarification": "CL-001"})

        admin1 = None
        if admin1_raw:
            low = admin1_raw.strip().lower()
            conflated = self.countries.get(low)
            if conflated and (not country or country == conflated["name"]):
                # Dataset sometimes places 'Nepal'/'Bhutan' in the State column.
                country = conflated["name"]
                notes.append({"rule": "DQ-003", "field": "admin1_raw", "value": admin1_raw,
                              "message": "State column contains country name; admin1 unknown",
                              "clarification": "CL-003"})
            else:
                a = self.admin1_alias.get(low)
                if a:
                    admin1 = a["name"]
                    if country is None:
                        country = self._country_name(a["country"])
                        notes.append({"rule": "DQ-012", "field": "country_raw",
                                      "value": None, "message": f"Country inferred as {country} from {admin1}",
                                      "clarification": "CL-002"})
                    elif country != a["country"]:
                        notes.append({"rule": "DQ-003", "field": "admin1_raw",
                                      "value": admin1_raw,
                                      "message": f"admin1 belongs to {a['country']} but country is {country}",
                                      "clarification": "CL-002"})
                else:
                    admin1 = title_case(admin1_raw)
                    notes.append({"rule": "DQ-003", "field": "admin1_raw", "value": admin1_raw,
                                  "message": "admin1 not in master", "clarification": "CL-004"})
        elif country is None and sheet == "Lichens":
            country = "India"
            notes.append({"rule": "DQ-012", "field": "country_raw", "value": None,
                          "message": "Country inferred as India for Lichens sheet",
                          "clarification": "CL-002"})

        admin2 = None
        if admin2_raw:
            low = admin2_raw.strip().lower()
            a1 = (admin1 or "").lower()
            admin2 = (self.admin2_by_admin1.get((a1, low))
                      or self.admin2_alias.get((a1, low))
                      or self.admin2_alias.get(("", low))
                      or title_case(admin2_raw))
            known = admin2 in set(self.admin2_by_admin1.values()) or (a1, low) in self.admin2_alias
            if not known:
                notes.append({"rule": "DQ-003", "field": "admin2_raw", "value": admin2_raw,
                              "message": "District not in validated master; proposed canonical spelling pending sign-off",
                              "clarification": "CL-006"})

        region = None
        if region_raw:
            region = self.region_vocab.get(region_raw.strip().lower())
            if region is None:
                notes.append({"rule": "DQ-013", "field": "region_raw", "value": region_raw,
                              "message": "Region is descriptive/locality-like, not in physiographic vocabulary",
                              "clarification": "CL-005"})

        if not country:
            notes.append({"rule": "DQ-002", "field": "country_raw", "value": None,
                          "message": "Country could not be resolved", "clarification": "CL-002"})

        in_scope = bool(country and country.lower() in self.countries and self.countries[country.lower()]["in_scope"])
        return {
            "country": country, "admin1": admin1, "admin2": admin2,
            "region": region, "in_himalayan_scope": in_scope, "notes": notes,
        }

    def _country_name(self, code: str) -> str:
        for c in self.definitions["master_tables"]["geo_country"]:
            if c["code"] == code:
                return c["name"]
        return code
