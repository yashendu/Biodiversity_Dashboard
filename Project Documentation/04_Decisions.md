# Biodiversity Dashboard — Design Decisions (ADR Register)

*Decisions recorded in the `Choice / Rationale / Trade-off` format required by `opencode.md` §5.2. Status: `Proposed` = recommended, awaiting confirmation; `Accepted` = assumption for Phase 1 design.*

---

## DDD-01 — Canonical relational model with config-driven sheet mapping
**Status:** Accepted for Phase 1 design

- **Choice:** Define one canonical relational model (geo, taxonomy, species, occurrence, publication, evidence) and map each Excel sheet to it through a versioned `dataset/column_mappings.yaml` (header aliases, positional disambiguation, transforms, DQ rules). Unknown populated columns are reported, not dropped.
- **Rationale:** The 13 sheets have 25–71 columns each, duplicate/typo headers, and different names for the same concept (`Country`/`Distribution (Country)`, `State`/`State/UT`/`Distribution(State)`, `Accepted name`/`Accepted_Nmae_After Taxonomic Hrmoization`). Bespoke readers would be brittle and would not scale to future publications or new sheets.
- **Trade-off:** Up-front mapping configuration and normalization effort; unusual sheet-specific columns need an extensible `occurrence_attribute` table or a new canonical field. Protects against future schema churn.

## DDD-02 — PostgreSQL and scalable components from day one
**Status:** Accepted (user direction 3)

- **Choice:** Use PostgreSQL from Phase 1 for master tables, DQ rules, quality layer, and reporting layer, with separate schemas/roles (`quality`, `reporting`, `audit`) inside one database/instance. Adopt scalable components from day one wherever there is no performance risk or operational concern (containerized stateless web tier, PostgreSQL, object-store-ready artifact abstraction). Defer MongoDB/MinIO until Phase 2 when raw publication blobs actually exist, so no idle infrastructure is carried unnecessarily.
- **Rationale:** The target architecture depends on relational constraints, versioned rules, RLS, append-only triggers, materialized views, and JSONB lineage — all native to PostgreSQL. Starting on PostgreSQL avoids a risky SQLite→PostgreSQL migration once publications, HITL, and mobile writes arrive, and keeps schema/role parity across phases.
- **Trade-off:** Slightly heavier Phase 1 deployment than a single SQLite file (one extra container, backup discipline). Accepted deliberately to avoid future rework; no performance concern on the 215-row baseline.

## DDD-03 — Non-relational artifact store for raw files, images, and scraped payloads
**Status:** Accepted for target architecture

- **Choice:** Store raw artifacts (downloaded PDFs/HTML, extracted JSON, species/citizen images) in MongoDB (metadata + arbitrary extracted payloads) plus an S3/MinIO-compatible object store for large blobs, each assigned a UUID `artifact_id`, SHA-256 checksum, source URL, fetch time, and license.
- **Rationale:** Publication PDFs, variable document structures, and image blobs do not belong in a normalized relational schema; immutable object storage with content addressing gives cheap dedupe, auditability, and independent scaling. Extracted *facts* are then promoted to the relational quality layer.
- **Trade-off:** Two additional infrastructure components in Phase 2+ and more operational surface. Phase 1 needs neither: the supplied Excel is small, so raw-row payloads and hashes are kept in the relational DB with the same lineage contract.

## DDD-04 — Strict separation of Raw → Quality → Reporting, with immutable reporting snapshots
**Status:** Accepted

- **Choice:** Dashboard and downstream systems read only a versioned reporting layer (`report_version`), never quality or raw tables. Publication of a new snapshot is atomic and curator-triggered.
- **Rationale:** Scientific corrections, in-progress extractions, and quarantined batches must never leak into public views. Versioned snapshots make every published figure reproducible and rollback trivial.
- **Trade-off:** Additional storage and a publish step; slight lag between approval and public visibility. Worth it for data integrity.

## DDD-05 — Human-in-the-loop (HITL) validation before publication
**Status:** Accepted

- **Choice:** Nothing scraped or user-submitted reaches the reporting layer without an identified scientist/curator approving it (with evidence quote, edit log, and reason). Phase 1 data is explicitly marked `source_as_published_unverified`.
- **Rationale:** Taxonomic names, synonyms, locations, and conservation statuses require expert judgement; automated extraction will produce false positives. The user's stated workflow explicitly calls for scientist audit.
- **Trade-off:** Manual review throughput limits ingest volume; mitigated by DQ pre-filtering, confidence ranking, and bulk review tools. Prevents scientific misinformation.

## DDD-06 — Data definitions, master tables, and DQ rules stored inside the relational DB
**Status:** Accepted

- **Choice:** Geography, taxon groups, ranks, conservation statuses, disciplines, publications, schema/data dictionary, and versioned DQ rules are rows in PostgreSQL with effective dates and versions; each ingestion/apply references exact rule and mapping versions.
- **Rationale:** The user requires data definitions, schema, master tables, and DQ rules to live in the relational DB with full governance; DB-resident rules enable curator edits with auditability and reproducible historical runs.
- **Trade-off:** More schema design and a rule engine instead of hardcoded checks; enables evolution without redeploys and preserves historical correctness.

## DDD-07 — First-class traceability and append-only auditability
**Status:** Accepted

- **Choice:** Every reported fact carries lineage to its source row/artifact and publication/reference; every mutation writes an append-only `audit_event` (actor, correlation ID, before/after JSON, reason), protected by DB triggers; master tables are temporally versioned (`valid_from`/`valid_to`) rather than destructively overwritten.
- **Rationale:** Scientific datasets must be defensible: a viewer must be able to answer "which publication, which row, which reviewer approved this, and what changed since?". Supports DB security and audit requirements.
- **Trade-off:** Additional write overhead and storage; simplified by batch-level correlation IDs and JSON diff columns.

## DDD-08 — Phased delivery: dashboard first, framework-ready from day one
**Status:** Accepted (per user direction)

- **Choice:** Build Phase 1 as a read-only dashboard over the supplied Excel using the canonical model, master tables, config-driven mapping, DQ report, and reporting-layer read path; defer scraping, admin/HITL, self-healing automation, and mobile to later phases while documenting their contracts now.
- **Rationale:** Delivers immediate value from the available dataset while proving the data backbone that future phases extend. Avoids building scrapers and auth before the data model and geographic/taxonomic scope are validated.
- **Trade-off:** Phase 1 does not yet demonstrate end-to-end publication ingestion; mitigated by designing all interfaces and schema now.

## DDD-09 — Workspace-standard Phase 1 stack (Flask + vanilla JS + Docker)
**Status:** Accepted

- **Choice:** Phase 1 web tier uses Flask (`app/main.py`), Jinja2 + vanilla JS/CSS, `config.yaml`, Dockerfile, `docker-compose.yml`, dark/light theme with CSS custom properties, inline SVG icons, responsive layout, and safe DOM rendering.
- **Rationale:** Consistent with `opencode.md` §7–§9 and every other product in the workspace; low operational overhead, no build step, easy to extend with an admin tab later.
- **Trade-off:** For complex faceted exploration or offline mobile features, a component framework would offer richer UX; can be added later behind the same JSON API.

## DDD-10 — Least-privilege security with no Phase 1 write surface
**Status:** Accepted

- **Choice:** Phase 1 exposes only read endpoints and grants the web service a reporting-only DB role; RBAC (public/scientist/curator/admin), signed sessions/OIDC, CSRF, CSP, and RLS are designed now and activated in Phase 2.
- **Rationale:** Minimizes attack surface before authentication exists; aligns with DB security principles and prepares for multi-role access.
- **Trade-off:** Admin and data-entry capabilities are unavailable until Phase 2, which is intentional for initial scope.

## DDD-11 — Bounded self-healing in CI/CD, never automated scientific approval
**Status:** Accepted for target architecture

- **Choice:** CI enforces migration, DQ, API-contract, and security gates; CD uses forward-only migrations, pre-deploy backups, health-gated rollout, and rollback. Runtime error logs drive bounded remediation (retry/backoff, worker restart, batch quarantine, dead-letter + human escalation).
- **Rationale:** The user wants integrity and a degree of self-healing; infrastructure/job failures are safe to automate, while scientific validity is not.
- **Trade-off:** Requires structured logging, error taxonomy, and runbooks; automation complexity is justified once scheduled ingestion and multiple services exist (Phase 3), not in Phase 1.

## DDD-12 — Mobile app as a client + quality-layer producer (single data backbone)
**Status:** Accepted for future design

- **Choice:** The future mobile app consumes the reporting API and submits citizen observations (photo → artifact store, GPS/elevation, taxon hint) into the same `QUALITY_PENDING` workflow, with an auditable points/levels ledger.
- **Rationale:** Avoids a second species database; citizens and publications feed the same scientist-reviewed pipeline, and gamification rewards only verified contributions.
- **Trade-off:** Requires privacy controls (EXIF stripping, coordinate fuzzing for sensitive species) and moderation capacity before launch.

## DDD-13 — Transparent provenance and source-as-published caveat
**Status:** Accepted

- **Choice:** Display reference/publication ID and source sheet/row on detail views; include a collapsible amber "How to Use" note that Phase 1 data is source-as-published and not validated by scientists; export provenance columns.
- **Rationale:** Prevents misuse of 215 unverified rows as an authoritative biodiversity checklist while still making them useful and traceable; matches `opencode.md` §9.3 disclaimer placement.
- **Trade-off:** Less "clean" presentation; high trust value for scientific and public users.

## DDD-14 — Geographic master validation and `virus` sheet inclusion
**Status:** Accepted for Phase 1 with scientist validation pending

- **Choice:** Keep the `virus` sheet as-is (displayed like the other 12 groups in Phase 1) and record a clarification question (`CL-013`) in the scientist-validation workbook about its public label and long-term scope. Prepare a draft Country / State / Region / District master from the dataset's structured geographic columns (`dataset/Biodiversity_Geo_Master_Draft_For_Scientist_Validation.xlsx`: 92 tuples, 96 geographic header inventories, 20 clarifications, 21 To Do items) for scientist sign-off; boundaries with clear structured Country/State/District pairings (66 rows) are marked high-confidence, ambiguous ones (26 rows) carry clarification IDs.
- **Rationale:** Preserves all 13 sheets without silently dropping data while making the geographic boundary explicit and scientist-validated before mapping freeze; the clarification sheet captures open questions without blocking documentation.
- **Trade-off:** Public views may show viruses and non-Himalayan distribution text until scientists confirm the authoritative scope; mitigated by the `in_himalayan_scope` flag proposed in `CL-001` and the transparent source-as-published caveat.

---

## DDD-15 — Open-source, reliable technology stack only
**Status:** Accepted (user direction 3)

- **Choice:** Use **open-source, mature, reliably maintained components only** across all layers to keep project cost low: PostgreSQL (relational system of record), MongoDB + MinIO/S3-compatible object storage (raw artifacts when needed), Python/Flask + vanilla JS/CSS (web), Ollama + open-weight local models (AI), Docker Compose / standard CI (GitHub Actions or similar), and open-source observability (structured logs, Prometheus/Grafana if needed). Any commercial component requires an explicit architectural decision and cost approval.
- **Rationale:** Avoids licence fees and per-seat/vendor lock-in for a public-interest scientific platform, keeps deployment portable across hosts, and matches existing workspace technology.
- **Trade-off / pitfalls to manage:**
  1. **No commercial SLA** — failures must be handled by our own monitoring, backups, restore drills, and bounded self-healing (Phase 3), not a vendor support contract.
  2. **Self-hosting TCO** — "free" software still costs ops time (patching, upgrades, tuning, security); keep the component count lean and defer MongoDB/MinIO until Phase 2.
  3. **Licence compliance** — audit transitive dependencies and model licences (some open-weight models have usage restrictions); maintain an SBOM in CI.
  4. **Security currency** — pin and regularly update base images and libraries; vulnerability scanning in CI is mandatory.
  5. **Skills/fragmentation** — prefer boring, widely adopted components with strong community support over niche tools; document runbooks so the project is not tied to one maintainer.
  6. **Scale limits** — open-source self-hosted stacks have finite capacity; design stateless services and partitioned/indexed tables so scaling out is a configuration change, and allow a documented commercial-managed exception if operational load exceeds the team's capacity.

## DDD-16 — Pluggable LLM provider: local Ollama by default, commercial API optional
**Status:** Accepted (user direction 3)

- **Choice:** All AI-assisted steps (publication relevance scoring, candidate extraction, evidence-quote grounding, optional image/embedding matching) call a **provider-agnostic LLM interface** configured in `config.yaml`. Default provider is **locally hosted Ollama** following `opencode.md` §13 (`host.docker.internal:11434`, `/api/generate` and `/api/embed`, explicit timeouts, temperature 0.0 for deterministic tasks, configurable generation and embedding models). Switching to a commercial API (OpenAI-compatible endpoint) is a config/credential change only — no application rewrite.
- **Rationale:** Zero per-token cost and full data privacy during development and scientific review, with a clean escape hatch if local model quality/latency is insufficient or a future deployment prefers a hosted model.
- **Trade-off / pitfalls to manage:**
  1. **Quality & latency variance** — local 7B–12B models on limited GPU VRAM can be slow or produce malformed JSON; enforce structured-output validation, timeouts, retries, and deterministic decoding; use LLM output only as *candidate* facts awaiting HITL approval.
  2. **Reproducibility** — record `provider`, `model_name`, `model_digest`/version, prompt template version, and decoding parameters alongside every AI-derived candidate in the audit trail; model upgrades can change verdicts.
  3. **Cost/privacy on switching** — commercial API calls introduce per-token cost and may transmit publication text/images off-host; require explicit approval and a data-classification check before enabling, with secrets strictly in environment/secret store.
  4. **Vendor lock-in** — keep prompts in `prompts.yaml` (workspace §10) and use a minimal provider abstraction (generate + embed) rather than provider-specific SDK features; validate an OpenAI-compatible contract in tests.
  5. **Embedding compatibility** — vector dimensions/semantics differ between local and hosted embedding models; versioned `embedding_model_id` stored with any vectors avoids mixing incomparable embeddings.

## DDD-17 — Interactive distribution map, eBird-style species cards, and fluid responsive header
**Status:** Accepted

- **Choice:** Add a Distribution Map tab showing the 131 georeferenced occurrences from the reporting layer, using self-hosted Leaflet 1.9.4 + leaflet.markercluster 1.5.3 (BSD-2-Clause / MIT) and Government of India NIC BharatMaps (Survey of India 1:50,000-derived) raster tiles served via a constrained same-origin proxy (amended 2026-12-27 from the original OSM tile choice for Indian boundary compliance). Colour markers by taxon group, cluster overlapping points, provide a filter-aware legend and side list, and click through to an eBird-inspired species information card with a large per-group vector illustration placeholder, taxonomy/names, occurrence-level geography, coordinates, elevation, conservation status, provenance and DQ flags. Reserve a logo placeholder, take institute header wording from `https://gbpihed.gov.in/index.php`, and show a master footer crediting "Prototype developed by Blooms Mobility Technologies for GBPIHED. Content owned and maintained by G.B. Pant National Institute of Himalayan Environment." (all in `config.yaml` → `branding`), and make layout fluid (`clamp()`, auto-fit grids, viewport-dependent page size, mobile/tablet breakpoints).
- **Rationale:** Makes spatial distribution and species-level detail usable on phones, tablets and large screens without adding proprietary map SDKs, API keys, or per-tile fees; keeps illustrations copyright-free and explicitly labelled as placeholders because the source workbook has no usable species photographs (the one `Reptiles!AJ` "Images" column is empty).
- **Trade-off / pitfalls to manage:**
  1. **Tile dependency** — NIC BharatMaps tiles require outbound HTTPS from the web container to `bharatmaps.gov.in`; `app/basemap.py` enforces z 3–16 and India/Nepal/Bhutan bounds, allowlists the upstream host, verifies TLS against a pinned public CA chain, caches up to 512 tiles, and serves a transparent 1×1 PNG on upstream failure. CSP stays `img-src 'self' data:`. Formal Survey of India certification under the National Map Policy, 2005 is required before government publication.
  2. **Placeholder imagery** — group-level vector illustrations are not species identifications; per-species licensed photographs (e.g. from validated curated sources) are deferred until rights and scientific review are cleared.
  3. **Coordinate accuracy** — mapped points inherit source coordinate quality and `DQ-010`/`DQ-011` caveats; no point is considered a verified presence record until scientist validation, and `map.max_points` bounds client payload size.

## DDD-18 — Three personas and Admin Portal login (local hashed accounts)
**Status:** Accepted (Phase 1 role segregation, read-only data)

- **Choice:** Define three personas: **Administrator** (full access), **Site-Moderator** (public read access + authority to validate data), and **General user** (view data only). All three share one common landing page (`/`) with general read access; elevated roles sign in via an **Admin Portal** (`/admin/login` → `/admin`) using a username/password combination. Accounts live in a gitignored local JSON file (`data/accounts.json`, override `BIODIV_ACCOUNTS_FILE`) with salted PBKDF2-HMAC-SHA256 hashes (600,000 iterations) managed by `python -m app.auth`; signed session cookies use an env secret (`BIODIV_SECRET_KEY`) or an auto-generated gitignored `data/session.key` persisted in the `authdata` Docker volume. Capabilities (`view_data`, `validate_data`, `manage_users`, `manage_config`, `view_audit`) are declared and displayed in a role-aware portal shell; no validation UI or DB write endpoints are enabled yet.
- **Rationale:** Separates public consumption from future HITL scientific validation and administration without fragmenting the public landing experience, and keeps secrets out of Git and the reporting database (`biodiv_reader` stays read-only).
- **Trade-off / pitfalls to manage:**
  1. **Local file store** — accounts are not centralised or HA; suitable for one-host Phase 1 deployment, revisit IdP/LDAP/OIDC if multiple instances or institutional SSO are required.
  2. **Credential handling** — generated passwords are shown once; rotate via `python -m app.auth rotate-password <user> --generate`. Password changes, role changes or removal invalidate active sessions immediately.
  3. **CSRF & brute force** — synchronizer CSRF tokens protect POST forms and login is throttled per (IP, username); set `BIODIV_COOKIE_SECURE=1` behind TLS.
  4. **Per-worker throttle** — with Gunicorn's 2 workers the in-memory login throttle is per-worker; move to shared storage if stricter global limits are needed.
  5. **No premature writes** — declaring `validate_data` / `manage_users` capabilities in the portal shell is not an approval to mutate data; validation workflows and scientist sign-off rules remain Phase 1 follow-ups.
