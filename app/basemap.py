"""Same-origin tile proxy for the Government of India approved basemap.

Serves NIC BharatMaps (Survey of India 1:50,000-derived) tiles through a
constrained endpoint so that browsers need no external tile host in CSP, no
upstream token is exposed, and requests are limited to the dashboard's region
and supported zoom levels.
"""
from __future__ import annotations

import logging
import math
import os
import ssl
import urllib.error
import urllib.parse
import urllib.request
from functools import lru_cache

from flask import Response

from .config import ROOT

log = logging.getLogger(__name__)

USER_AGENT = "GBPIHED-Himalayan-Biodiversity-Dashboard/1.0 (+https://124.123.88.71/biodiversity/)"
UPSTREAM_HOST_PREFIX = "https://bharatmaps.gov.in/publishing/rest/services/bharatmaps/"
CERT_FILE = ROOT / "deploy" / "certs" / "bharatmaps-chain.pem"
MIN_ZOOM = 3
MAX_ZOOM = 16
# Regional guard: India, Nepal and Bhutan plus surrounding cartographic context.
LON_RANGE = (60.0, 105.0)
LAT_RANGE = (8.0, 42.0)
MAX_TILE_BYTES = 512 * 1024

# 1x1 transparent PNG used when the upstream is temporarily unavailable.
_TRANSPARENT_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000a49444154789c63000100000500010d0a2db40000000049454e44ae426082"
)


def tile_in_region(z: int, x: int, y: int) -> bool:
    """True when the Web Mercator tile intersects the portal's allowed region."""
    n = 2 ** z
    if not (0 <= x < n and 0 <= y < n):
        return False
    lon_w = x / n * 360.0 - 180.0
    lon_e = (x + 1) / n * 360.0 - 180.0
    lat_n = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n))))
    lat_s = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + 1) / n))))
    return (lon_e >= LON_RANGE[0] and lon_w <= LON_RANGE[1]
            and lat_s <= LAT_RANGE[1] and lat_n >= LAT_RANGE[0])


def upstream_url(cfg: dict, z: int, x: int, y: int) -> str | None:
    """Build the allowlisted upstream URL (ArcGIS uses /z/y/x); None if unconfigured."""
    template = cfg.get("map", {}).get("upstream_tile_url") or ""
    if not template.startswith(UPSTREAM_HOST_PREFIX) or "{z}" not in template:
        return None
    url = template.format(z=z, x=x, y=y)
    token = os.environ.get("BIODIV_BASEMAP_TOKEN", "").strip()
    if token:
        url += ("&" if "?" in url else "?") + "token=" + urllib.parse.quote(token)
    return url


@lru_cache(maxsize=512)
def fetch_upstream_tile(url: str, timeout: float = 8.0) -> bytes | None:
    """Fetch and verify a single PNG from the pinned GoI upstream; None on failure."""
    try:
        ctx = (ssl.create_default_context(cafile=str(CERT_FILE))
               if CERT_FILE.is_file() else ssl.create_default_context())
        req = urllib.request.Request(
            url, headers={"User-Agent": USER_AGENT, "Accept": "image/png"}
        )
        with urllib.request.urlopen(req, context=ctx, timeout=timeout) as resp:
            if resp.status != 200 or "image/png" not in (resp.headers.get("Content-Type") or ""):
                return None
            data = resp.read(MAX_TILE_BYTES + 1)
            if len(data) > MAX_TILE_BYTES or not data.startswith(b"\x89PNG\r\n\x1a\n"):
                return None
            return data
    except (urllib.error.URLError, OSError, ValueError) as exc:
        log.warning("NIC BharatMaps tile fetch failed: %s", exc)
        return None


def proxy_tile(cfg: dict, z: int, x: int, y: int) -> Response:
    """Serve one GoI-approved basemap tile or a safe empty tile."""
    if not (MIN_ZOOM <= z <= MAX_ZOOM) or not tile_in_region(z, x, y):
        return Response(status=400)
    url = upstream_url(cfg, z, x, y)
    if not url:
        return Response(status=404)
    data = fetch_upstream_tile(url)
    if data is None:
        return Response(_TRANSPARENT_PNG, mimetype="image/png",
                        headers={"Cache-Control": "public, max-age=60",
                                 "X-Basemap-Status": "upstream_unavailable"})
    return Response(data, mimetype="image/png",
                    headers={"Cache-Control": "public, max-age=86400",
                             "X-Basemap-Source": "NIC BharatMaps, Govt. of India"})
