# Public Access — Biodiversity Dashboard

## 1. Live HTTPS URL (active now)

A Cloudflare quick tunnel container fronts the local dashboard on port 6060:

```bash
docker compose -p biodiversity-public -f docker-compose.public.yml up -d
docker logs biodiversity-public-tunnel-1 2>&1 | grep trycloudflare.com
```

Current URL: `https://non-manufacturing-frank-concerts.trycloudflare.com`

**Caveat:** Cloudflare quick-tunnel hostnames are ephemeral — a new hostname is assigned whenever the tunnel container is recreated. Check `docker logs` after any restart of `biodiversity-public-tunnel-1`.

Verify:
```bash
curl -fsS https://<host>.trycloudflare.com/api/health
curl -fsS https://<host>.trycloudflare.com/api/overview
```

## 2. Stable public URL (nginx — installed and verified)

**Live:** `https://124.123.88.71/biodiversity/` and `https://dev.bloomsmobility.com/biodiversity/` (verified 200 for `/`, `/api/health`, `/api/species/gallery`, `/api/media/sources`, `/api/glossary`, `/static/app-discovery.js`, self-hosted media and `/admin/login`).

The workspace's public nginx server already serves `https://124.123.88.71` and `https://dev.bloomsmobility.com` with Let's Encrypt certificates and auto-includes `/etc/nginx/sites-available/projects/*.conf`. The config was installed from the workspace root with:

```bash
sudo cp /home/bloomsmobility/lab/aiprojects/Biodiversity-dashboard/deploy/nginx-biodiversity.conf \
       /etc/nginx/sites-available/projects/biodiversity.conf
sudo nginx -t && sudo systemctl reload nginx
curl -fsS https://124.123.88.71/biodiversity/api/health
curl -fsS https://dev.bloomsmobility.com/biodiversity/api/health
```

This exposes the portal using the existing TLS certificate — no port forwarding or new certificate needed. To disable it: `sudo mv /etc/nginx/sites-available/projects/biodiversity.conf{,.disabled} && sudo systemctl reload nginx`.

Flask's `ProxyFix` (`x_for=1, x_proto=1, x_prefix=1`) reads `X-Forwarded-Proto` and `X-Forwarded-Prefix` from nginx, so links, redirects, API calls and static assets are generated under `/biodiversity/`, and session cookies automatically get the `Secure` attribute over HTTPS.

## 3. Hardening applied for public exposure

| Control | Implementation |
|---|---|
| Transport | HTTPS at Cloudflare edge or existing nginx TLS; session cookie gets `Secure` on `X-Forwarded-Proto: https` (and via `BIODIV_COOKIE_SECURE=1`) |
| Public data access | Read-only `biodiv_reader` DB role with SELECT on `reporting` only |
| HITL write path | Separate least-privilege `biodiv_reviewer` role: SELECT on quality/reporting, INSERT on `quality.review_decision` and `audit.audit_event`, UPDATE only `dq_issue.resolution_status` and `geo_admin2.validation_status` |
| Authentication | PBKDF2-HMAC-SHA256 (600k iterations) local accounts in gitignored `authdata` volume; `HttpOnly`, `SameSite=Lax`, signed cookies; CSRF tokens on all POSTs; 5-attempt / 15-minute per-(IP, username) login throttle |
| Browser security | CSP `default-src 'self'`, `img-src 'self' data:` (no external tile/image hosts), `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`, `textContent`-only DOM rendering |
| India-approved basemap | Same-origin `/api/map/tiles/<z>/<x>/<y>.png` proxy fetches GoI NIC BharatMaps (Survey of India 1:50,000-derived) tiles with z 3–16 + regional bounds allowlist, host allowlist, pinned public CA chain (`deploy/certs/bharatmaps-chain.pem`), PNG validation, 512-tile LRU cache and transparent-tile fallback; GoI attribution and National Map Policy caveat visible on the map. Optional `BIODIV_BASEMAP_TOKEN` for an authorized upstream account. |
| Content provenance | Three-tier separation in `app/static/media/manifest.json` / `/api/media/sources`: `provided_dataset` scientific facts, `public_web` credited illustration-only Commons photos and GoI basemap, `ai_generated` none used |
| Audit | Append-only `audit.audit_event` trigger; every HITL decision records before/after state and reviewer |

Accounts `administrator` and `site_moderator` already exist in the `authdata` volume. Rotate credentials before wider announcement:

```bash
docker compose exec -T web python -m app.auth rotate-password administrator --generate
docker compose exec -T web python -m app.auth rotate-password site_moderator --generate
```

If you want to restrict the Admin Portal while clarifications are pending, block `/admin` at nginx (or stop the quick tunnel and expose only the stable nginx URL with a `location /biodiversity/admin { return 403; }` rule).
