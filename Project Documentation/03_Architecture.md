# Biodiversity Dashboard — Architecture

*Layered, configurable architecture for Himalayan biodiversity data: from a Phase 1 read-only Excel-backed dashboard to a governed publication-ingestion, HITL-validation, and citizen-science platform.*

## 1. Architectural Summary

The system is organized into **four independently evolvable data/processing zones** plus a presentation tier, with a single canonical relational model as the system of record:

1. **Acquisition / Scraping Zone** (future): configurable source discovery, relevance filtering, periodic download, extraction.
2. **Raw / Non-Relational Artifact Zone** (future): immutable files, images, and extracted payloads with UUIDs, hashes, and provenance.
3. **Quality / Governance Zone** (relational DB): canonical schema, master tables, data-definition catalog, versioned DQ rules, editable/auditable records, HITL workflow, lineage and audit logs.
4. **Reporting / Serving Zone** (relational DB): curated, versioned, read-optimized snapshots consumed by dashboards and downstream systems.
5. **Presentation Tier**: Phase 1 public web dashboard; future admin console and mobile app.

Phase 1 implements zones 3–5 over the supplied Excel file (with config-driven ingestion and a DQ report) and defines the contracts for zones 1–2 so Phase 2 plugs in without redesign.

---

## 2. High-Level Layered Architecture

```
                         PUBLIC USERS (Phase 1)
                                   │
                    ┌──────────────▼──────────────┐
                    │  PRESENTATION TIER          │
                    │  Web Dashboard (Flask +     │       FUTURE
                    │  vanilla JS, theme, SVG)    │◄──── Admin Console
                    │  /api/health /api/overview  │◄──── Mobile App (P4)
                    │  /api/occurrences /export   │
                    └──────────────┬──────────────┘
                                   │ read-only, reporting DB role
                    ┌──────────────▼──────────────────────────────────┐
                    │  REPORTING / SERVING LAYER (PostgreSQL)         │
                    │  report_species / report_occurrence /           │
                    │  report_geo_summary / report_taxon_summary      │
                    │  report_version · immutable snapshots · indexes │
                    └──────────────▲──────────────────────────────────┘
                                   │ promote (curator-approved, versioned)
                    ┌──────────────┴──────────────────────────────────┐
                    │  QUALITY / GOVERNANCE LAYER (PostgreSQL)        │
                    │  canonical schema · master tables · DQ rules    │
                    │  workflow_state · HITL queue · audit_event      │
                    │  ingestion_batch · raw_row_ref · lineage        │
                    └──────────────▲──────────────────────────────────┘
                                   │ extract / map / DQ / assign UUID
   ┌───────────────────────────────┴───────────────────────────────┐
   │  RAW / NON-RELATIONAL ARTIFACT ZONE (MongoDB + MinIO/S3)      │
   │  artifact_id (UUID) · sha256 · blobs (PDF/HTML/images) ·      │
   │  raw JSON payload · source URL · fetched_at · license         │
   └──────────────▲───────────────────────────────▲────────────────┘
                  │ download/store                │ photo upload (P4)
   ┌──────────────┴────────────────────┐   ┌──────┴───────────────┐
   │  ACQUISITION / SCRAPING ZONE (P2) │   │  MOBILE CAPTURE (P4) │
   │  source + keyword config          │   │  GPS/elevation/photo │
   │  relevance scoring · scheduler    │   │  EXIF strip · match  │
   │  robots/license/rate-limit checks │   │  points/levels       │
   └───────────────────────────────────┘   └──────────────────────┘

   PHASE 1 SHORTCUT: dataset/*.xlsx ──config-driven ingest──► Quality ─► Reporting
                     (raw row hash + raw payload preserved in DB)
```

### Request Flow (Phase 1)

1. Browser requests `/` → Flask renders Jinja2 shell with theme init and initial published snapshot metadata.
2. Browser fetches `/api/overview`, `/api/geography`, `/api/taxa`, `/api/occurrences` with facet parameters.
3. Flask validates parameters and queries the **reporting layer only** via a read-only DB role.
4. JSON response renders with safe DOM APIs (`textContent`, URL allowlist), status dot derived from `/api/health`.
5. Exports (`/api/export`) stream filtered rows with provenance columns from the same reporting snapshot.

### Data Flow (Phase 2 target, end-to-end)

1. Scheduler reads `source_config` (URLs, keywords, frequency) from DB; discovers candidate publications.
2. Relevance scorer records keyword/config match decision + evidence; irrelevant items are logged and dropped.
3. Downloader checks robots.txt/license/rate limits, stores payload in object store + metadata in MongoDB, assigns `artifact_id` + SHA-256.
4. Extractor parses text/tables/images, generates candidate facts with evidence quotes, loads them into `QUALITY_PENDING` with lineage to `artifact_id`.
5. DQ engine runs versioned rules from `dq_rule`; failures become `dq_issue` rows.
6. Scientist/curator reviews candidates in the HITL queue (approve/reject/edit); all actions append to `audit_event` and `workflow_transition`.
7. Curator publishes a new `report_version` from approved records; reporting views swap atomically; dashboard and downstream systems see the new snapshot.
8. Structured error logs feed the integrity/self-healing controller (§7).

---

## 3. Deployment Architecture

### 3.1 Phase 1 (initial delivery, aligned with workspace standard)

```
Host (Docker Compose, internal network)
┌──────────────────────────────────────────────────────────┐
│ biodiversity-dashboard-web  (python:3.11-slim + gunicorn)│
│   :6060 -> :5000  (host port confirmed available)        │
│   mounts: ./config.yaml, ./dataset (read-only)           │
│   roles: read-only reporting DB connection               │
└───────────────────────────┬──────────────────────────────┘
                            │ SQL (reporting role)
┌───────────────────────────▼──────────────────────────────┐
│ relational DB: PostgreSQL 16 (day-one system of record)  │
│   persisted volume; schema + master + DQ + reporting     │
└──────────────────────────────────────────────────────────┘
```

Phase 1 includes an **ingestion job** (CLI/entrypoint step) that reads `dataset/Him Biodiversity Data Sets.xlsx` through `dataset/column_mappings.yaml` and the scientist-validated geographic master (`dataset/Biodiversity_Geo_Master_Draft_For_Scientist_Validation.xlsx` → DB seed), populates master/quality/reporting tables, and emits the DQ report. It is idempotent and runs before the web service serves traffic. Scalable components (stateless containerized web tier, PostgreSQL) are used from day one; MongoDB/MinIO are introduced at Phase 2 when raw blobs exist.

### 3.2 Target (Phase 2–3)

```
compose / orchestrator
├── web (dashboard + admin API)          [reporting reader + RBAC]
├── ingest-worker (scheduler + fetcher)  [raw writer]
├── extractor (parser + DQ runner)       [raw reader, quality writer]
├── review-api / HITL UI                 [quality writer, audited]
├── curator-publisher                    [quality reader → reporting writer]
├── ai-provider-adapter (Ollama default; optional commercial API)
├── error-controller / health monitor    [bounded self-healing actions]
├── postgresql (quality + reporting schemas/DBs, backups)
├── mongodb (raw artifact metadata)
└── minio/s3 (PDF/HTML/image blobs)
```

All services share a correlation-ID-aware structured log stream; no service has blanket DB write access.

---

## 4. Project Directory Tree (target structure)

```
Biodiversity-dashboard/
├── Project Documentation/
│   ├── 01_Requirements.md
│   ├── 02_Design.md
│   ├── 03_Architecture.md
│   ├── 04_Decisions.md
│   └── 05_Roadmap_and_Open_Questions.md
├── dataset/
│   ├── Him Biodiversity Data Sets.xlsx
│   └── column_mappings.yaml            # future: versioned mapping config
├── app/
│   ├── __init__.py
│   ├── main.py                         # Flask app + routes
│   ├── config.py                       # config.yaml loader
│   ├── database.py                     # connection, migrations, roles
│   ├── ingest.py                       # Excel → canonical → reporting (P1)
│   ├── dq.py                           # versioned DQ rule engine
│   ├── queries.py                      # reporting-layer read queries
│   ├── templates/
│   │   └── index.html                  # single-page dashboard
│   └── static/                         # CSS/JS if split from template
├── migrations/                         # forward-only versioned SQL
├── tests/                              # unit, DQ, API, UI, integration
├── config.yaml
├── requirements.txt
├── Dockerfile
├── docker-compose.yml
└── README.md
```

*(This is the planned layout; no application code is created in this documentation phase.)*

---

## 5. Data Governance Architecture

| Principle | Mechanism |
|---|---|
| **Traceability** | `occurrence → publication_evidence → raw_row_ref → ingestion_batch (file SHA-256)` and, in P2, `→ artifact_id (UUID + blob SHA-256 + source URL + quote/page)` |
| **Auditability** | Append-only `audit_event` with actor, correlation ID, before/after JSON, reason; `workflow_transition` for state changes; DB triggers prevent mutation of audit rows |
| **Data definitions in DB** | Master tables (`geo_*`, `taxon_*`, `conservation_status`, `discipline`, `publication`) + `dq_rule` catalog + generated data dictionary, all versioned with effective dates |
| **Reproducibility** | Each `ingestion_batch` and `report_version` records mapping config version, DQ rule versions, and source checksum |
| **Idempotency** | Content hashes + deterministic keys; re-running a batch never duplicates canonical records |
| **Separation of duties** | Raw writer ≠ quality curator ≠ reporting publisher ≠ public reader, enforced via DB roles/RLS |

---

## 6. Security Architecture

| Layer | Control |
|---|---|
| Network | Internal compose network; only web port published; DB/object stores never exposed to host |
| Identity (P2+) | Signed session cookies or OIDC; RBAC roles `public`, `scientist`, `curator`, `admin`; MFA recommended for curators |
| Database | Least-privilege roles, RLS between zones, parameterized SQL, encrypted backups, TLS in transit for remote DB |
| Application | CSRF protection on write routes, strict CSP, safe DOM rendering, http/https link allowlist, SSRF protection on fetch URLs |
| Artifacts | File size/type limits, checksum verification, sandboxed parsing, license/robots enforcement, virus/malware scan where feasible |
| Citizen data (P4) | EXIF removal, coordinate fuzzing for sensitive species, consent and retention controls, moderation before publication |
| Operations | Secrets from env/secret store, audit log shipping, periodic restore drills |

---

## 7. CI/CD & Bounded Self-Healing

```
  COMMIT ─► CI QUALITY GATES ─► BUILD IMAGE ─► PRE-DEPLOY BACKUP
                 │                                    │
                 │ (fail → block merge)                ▼
                 │                         DEPLOY (forward-only migrations)
                 │                                    │
                 └────────────► HEALTH + DQ SMOKE GATE ◄┘
                                      │            │
                                 pass │            │ fail → ROLLBACK snapshot/image
                                      ▼
                              RUNNING SERVICES
                                      │ structured error logs
                                      ▼
                     ERROR CLASSIFIER (error_code, correlation_id)
                       ├─ transient (network/lock) ─► retry + backoff
                       ├─ worker unhealthy          ─► restart, quarantine batch
                       ├─ DQ threshold breach       ─► halt, dead-letter, alert curator
                       ├─ migration/health fail     ─► auto-rollback
                       └─ unknown/repeated          ─► human escalation
```

**Invariant:** self-healing is limited to infrastructure and job mechanics. Scientific relevance and species identity always require a named human reviewer; no automated promotion of unverified content.

**CI gates (minimum):**
- Forward-only schema migration check and constraint validation.
- Unit tests for mapping/normalization/DQ rules on golden fixtures (including the supplied Excel).
- API contract tests (success and error cases) + frontend syntax and safe-link checks.
- Dependency and base-image vulnerability scan.
- Ephemeral compose smoke test: ingest → `/api/health` → key API routes → DQ report.

---

## 8. Mobile Extension Point (Phase 4)

The mobile app is a **client of the reporting API plus a producer into the quality layer**:

- Read: same `/api/species`, `/api/occurrences`, `/api/media` contracts (offline cache optional).
- Write: `POST /api/observations` with photo blob (→ artifact store), GPS/elevation (device sensors or DEM lookup), taxon hint, observer consent.
- Match service: photo similarity + geographic/elevation plausibility against reporting-layer species/media; returns ranked existing matches or "propose new finding".
- Findings enter `QUALITY_PENDING` with `origin_type=citizen`, are moderated by scientists, and once approved contribute to reporting and award auditable points/levels.

Keeping media in the same artifact store and observations in the same quality schema avoids a second data silo.

---

## 9. API Reference Summary

See `02_Design.md` §5.3–§5.4 for the full endpoint tables (Phase 1 public read API, future admin/HITL/mobile endpoints) and Security Considerations table (§8 of that document).

---

## 10. Known Limitations & Risks

| Limitation / Risk | Mitigation / Next step |
|---|---|
| Source workbook has 13 incompatible schemas, duplicate/typo headers, mojibake, sparse coordinates, inconsistent statuses | Config-driven mapping + DQ report; master alias curation; no silent drops |
| `virus` sheet is neither flora nor fauna | Kept as-is in Phase 1 per user direction; public label / long-term scope requested in clarification `CL-013` of the scientist-validation workbook |
| Himalayan geographic boundary is not formally defined in the dataset | 92-row draft Country/State/Region/District master + 20 clarifications prepared for scientist validation (`dataset/Biodiversity_Geo_Master_Draft_For_Scientist_Validation.xlsx`); mapping freeze follows sign-off |
| No taxonomic backbone harmonization in Phase 1 | Use source accepted names; plan GBIF/CoL/IUCN integration for later phase |
| Publication scraping licenses/robots/rate limits vary | Per-source compliance checks + attribution before enabling Phase 2 |
| Open-source-only stack has no vendor SLA and shifts ops burden to us | Lean component count, CI vulnerability scans, backups + restore drills, bounded self-healing; see pitfalls in `DDD-15` |
| Local LLM quality/latency and model drift | Provider-agnostic adapter with Ollama default and optional commercial API; structured-output validation, model/version recorded per candidate; see `DDD-16` |
| No authentication in Phase 1 | No write APIs exposed; admin/RBAC deferred to Phase 2 with design ready |
