"""Curate public-web species photographs into self-hosted static media with full attribution.

Scientific data stays exclusively in the provided source workbook (reporting.* snapshots).
Web-sourced photographs are enrichment illustrations only: their provenance is stored in a
separate manifest and displayed explicitly in the UI, never as occurrence evidence.

Run: python3.10 deploy/curate_media.py
"""
from __future__ import annotations

import datetime as dt
import html
import json
import re
from pathlib import Path
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
MEDIA_DIR = ROOT / "app" / "static" / "media" / "species"
MANIFEST = ROOT / "app" / "static" / "media" / "manifest.json"
UA = "HimalayanBiodiversityPrototype/1.0 (educational; contact: dev@bloomsmobility.com)"
API = "https://commons.wikimedia.org/w/api.php"

ALLOWED_LICENSES = {
    "CC0", "Public domain", "CC BY 4.0", "CC BY 3.0", "CC BY 2.0",
    "CC BY-SA 4.0", "CC BY-SA 3.0", "CC BY-SA 2.0",
}

# Exact Commons file titles, chosen to match an accepted or reported species name
# in reporting.report_occurrence (species_id verified against the live DB at curation time).
CURATED = [
    ("d1a64a9fff2da8c8909135d3", "Acridotheres tristis", "File:Common myna (Acridotheres tristis) Upolu.jpg"),
    ("75d0369deee37a8731afff26", "Polyplectron bicalcaratum", "File:Grey Peacock-Pheasant.jpg"),
    ("1b36a105701568d0d431f54c", "Rhyticeros undulatus", "File:Rhyticeros undulatus.jpg"),
    ("7221bb6d21ba41b2ffcfb142", "Crocodylus palustris", "File:Mugger crocodile (Crocodylus palustris) Gal Oya.jpg"),
    ("e4bb2634adc673e80c892880", "Lissachatina fulica", "File:Achatina fulica.jpg"),
    ("ee09555639d0645674c6bf67", "Duttaphrynus melanostictus", "File:Asian common toad (Duttaphrynus melanostictus).jpg"),
    ("f137d90aaa7f70189d96dc89", "Euphlyctis cyanophlyctis", "File:Euphlyctis cyanophlyctis.jpg"),
    ("f83b3ef4556f2ca9d30caced", "Ganoderma lucidum", "File:Ganoderma lucidum 102921711.jpg"),
    ("7ff1f1ce73a6d08af42cf948", "Diplazium esculentum", "File:Starr 030807-8009 Diplazium esculentum.jpg"),
    ("060770032840713bac5791f6", "Chrysocoris stollii", "File:Chrysocoris stollii.jpg"),
    ("eec52e91da69546d42a8aa26", "Labeo catla", "File:Catla catla.JPG"),
    ("5f6166a0138f6d3a550ab25b", "Lophura leucomelanos", "File:Lophura leucomelanos.jpg"),
]


def _get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=40) as resp:
        return resp.read()


def _text(value: dict) -> str:
    raw = html.unescape(re.sub(r"<[^>]+>", " ", value.get("value", "")))
    return re.sub(r"\s+", " ", raw).strip()


def main() -> None:
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    titles = [t for _, _, t in CURATED]
    params = {
        "action": "query", "titles": "|".join(titles), "prop": "imageinfo",
        "iiprop": "url|extmetadata|mime|size", "iiurlwidth": "800", "format": "json",
    }
    data = json.loads(_get(API + "?" + urllib.parse.urlencode(params)))
    by_title = {p["title"].replace("_", " "): p for p in data["query"]["pages"].values()}

    entries = []
    for species_id, accepted_name, title in CURATED:
        page = by_title.get(title.replace("_", " "))
        if not page or "imageinfo" not in page:
            raise RuntimeError(f"Commons file missing: {title}")
        ii = page["imageinfo"][0]
        em = ii.get("extmetadata", {})
        license_name = _text(em.get("LicenseShortName", {}))
        if license_name not in ALLOWED_LICENSES:
            raise RuntimeError(f"Disallowed license {license_name!r} for {title}")
        mime = ii.get("mime")
        if mime not in ("image/jpeg", "image/png", "image/webp"):
            raise RuntimeError(f"Unsupported mime {mime} for {title}")
        ext = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}[mime]
        local_name = species_id + ext
        local_path = MEDIA_DIR / local_name
        thumb_url = ii.get("thumburl") or ii["url"]
        local_path.write_bytes(_get(thumb_url))
        entries.append({
            "species_id": species_id,
            "dataset_name": accepted_name,
            "name_match": "accepted_or_reported_name",
            "provenance": "public_web",
            "provider": "Wikimedia Commons",
            "file_page": ii["descriptionurl"],
            "source_url": ii["url"],
            "local_file": f"media/species/{local_name}",
            "author": _text(em.get("Artist", {})) or "See Commons file page",
            "license": license_name,
            "license_url": _text(em.get("LicenseUrl", {})),
            "credit": _text(em.get("Credit", {}))[:300],
            "retrieved_at": dt.date.today().isoformat(),
            "purpose": "illustration_only_not_occurrence_evidence",
        })

    manifest = {
        "schema_version": "1.0",
        "segregation_policy": (
            "Scientific facts come ONLY from the provided GBPIHED source workbook "
            "(immutable reporting.* snapshots and the built-in per-group SVG symbols). "
            "Public-web photographs are separate illustration enrichment with attribution "
            "and license; they are never used as occurrence, identification or validation evidence. "
            "AI-generated imagery is not used for species depictions; if added later it must "
            "carry provenance='ai_generated' and a visible AI-generated label."
        ),
        "provided_dataset": {
            "provenance": "provided_dataset",
            "description": "Source-as-published Excel workbook; species facts, geography, status and per-group placeholder symbols.",
            "validation": "unverified_pending_scientist_clarifications_CL-001_to_CL-020",
        },
        "entries": entries,
    }
    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {len(entries)} attributed images and {MANIFEST}")


if __name__ == "__main__":
    main()
