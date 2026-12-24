# Biodiversity Dashboard — Detailed Design

*Canonical data model, mapping and quality design, dashboard UX/API contracts, and forward-compatible interfaces. Companion to `01_Requirements.md` and `03_Architecture.md`.*

---

## 1. Design Principles

1. **Canonical core, heterogeneous edges.** One canonical relational model for geography, taxonomy, occurrences, publications, and evidence; per-source column aliases live in versioned mapping configuration.
2. **Raw is sacred.** Every ingested source row/artifact is preserved byte-for-byte with a content hash before normalization; normalized data always points back to raw lineage.
3. **Three data states, one identity.** `RAW` (non-relational artifacts) → `QUALITY` (editable, auditable, HITL) → `REPORTING` (immutable published views). A record's identity is stable across all three.
4. **Rules as data.** Controlled vocabularies, master tables, and DQ rules are rows in the relational DB with versions and effective dates, not scattered constants in code.
5. **Config before code.** New sheets, aliases, keywords, and sources are added through configuration; code changes are reserved for new behavior.
6. **Read path decoupled from write path.** The dashboard reads only the reporting layer so ingestion/review work never blocks or corrupts public views.

---

## 2. Canonical Domain Model (Relational)

### 2.1 Master / Reference Tables (governed in DB)

| Table | Purpose | Key columns |
|---|---|---|
| `geo_country` | Countries in scope | `country_id`, `iso_code`, `name`, `valid_from`, `valid_to` |
| `geo_admin1` | State / UT (India), Province (Nepal), Bhutan admin1 | `admin1_id`, `country_id`, `name`, `name_aliases`, `type`, `valid_from`, `valid_to` |
| `geo_admin2` | District / dzongkhag | `admin2_id`, `admin1_id`, `name`, `name_aliases`, `valid_from`, `valid_to` |
| `geo_site` | Protected area, locality, river, landmark | `site_id`, `admin2_id`, `name`, `site_type` |
| `taxon_group` | Sheet/functional group (Fishes, Birds, Lichens, …) | `group_id`, `code`, `name`, `kingdom`, `in_scope` |
| `taxon_rank` | Controlled rank (Species, Sub-species, Strain, Serotype, Lichen, …) | `rank_id`, `canonical_rank`, `synonyms` |
| `conservation_status` | Normalized IUCN/other status vocabulary | `status_id`, `code` (LC/NT/VU/CR/EN/DD/NE/…), `label`, `authority`, `source_text` |
| `discipline` | Ecology, Taxonomy, Ethnobiology, Molecular Biology, … | `discipline_id`, `name`, `parent_id` |
| `publication` | Publication / reference catalog | `publication_id`, `reference_code`, `title`, `authors`, `year`, `url`, `doi`, `license`, `source_type` |

*Design note:* `name_aliases` and `source_text` let the same master row absorb spelling variants from the 13 sheets (`Jammu & Kashmir` / `Jammu and Kashmir`, `LC` / `Least concerned`, `south tripura` / `South Tripura`) without duplicating geography or status concepts. Alias resolution is logged with a confidence value; ambiguous matches become DQ issues for review.

### 2.2 Core Fact Tables

| Table | Purpose | Key columns |
|---|---|---|
| `species` | Canonical taxon identity | `species_id`, `group_id`, `scientific_name`, `accepted_name`, `author`, `rank_id`, `family`, `genus`, `order_name`, `class_name`, `phylum`, `kingdom`, `taxonomic_source`, `harmonization_confidence`, `created_at`, `updated_at` |
| `species_name` | Reported names, synonyms, common/English/Hindi/vernacular names | `name_id`, `species_id`, `name`, `name_type`, `language`, `is_reported_name` |
| `occurrence` | One species–place–time observation from a publication (or later a citizen submission) | `occurrence_id`, `species_id`, `country_id`, `admin1_id`, `admin2_id`, `site_id`, `year`, `lower_elevation_m`, `upper_elevation_m`, `latitude`, `longitude`, `coord_precision`, `habitat`, `discipline_id`, `evidence_text`, `origin_type` (`publication`/`citizen`), `validation_status`, `report_version` |
| `occurrence_attribute` | Extensible source-specific attributes without schema churn | `occurrence_id`, `attribute_key`, `attribute_value`, `value_type`, `unit` |
| `publication_evidence` | Links occurrences to publications and raw artifacts | `evidence_id`, `occurrence_id`, `publication_id`, `artifact_id`, `source_sheet`, `source_row_number`, `quote`, `page_or_locator` |
| `species_media` | Images/photos (placeholder in P1; active in P2/P4) | `media_id`, `species_id`, `occurrence_id`, `artifact_id`, `caption`, `license`, `rights_holder` |

### 2.3 Lineage, Quality & Audit Tables (shared across P1–P3)

| Table | Purpose |
|---|---|
| `ingestion_batch` | Batch ID, source file/URL, checksum, started/finished, counts, DQ summary, operator |
| `raw_row_ref` | Maps each canonical `occurrence_id` back to `ingestion_batch`, `source_sheet`, `source_row_number`, `raw_payload_hash` |
| `dq_rule` | Rule ID, target table/column, expression (SQL or declarative), severity (`error`/`warning`/`info`), version, active flag, description |
| `dq_run` | Rule execution per batch: rule version, rows checked, pass/fail counts |
| `dq_issue` | Individual violations: `occurrence_id`, `rule_id`, `field`, `observed_value`, `message`, `resolution_status`, `reviewer_id` |
| `workflow_transition` | HITL state machine history: `entity_type`, `entity_id`, `from_status`, `to_status`, `actor_id`, `reason`, `correlation_id` |
| `audit_event` | Append-only log: `actor_id`, `action`, `entity_type`, `entity_id`, `before_json`, `after_json`, `correlation_id`, `occurred_at` |
| `app_user`, `role`, `user_role` | Future auth/RBAC (public is anonymous; scientist/curator/admin seeded in P2) |
| `config_version` | Versioned mapping/source/DQ configuration snapshots referenced by batches |

### 2.4 Status Lifecycle

```
RAW_RECEIVED ──► EXTRACTED ──► QUALITY_PENDING ──► QUALITY_NEEDS_REVIEW
                                     │                    │        │
                                     │                    │        └──► QUALITY_REJECTED
                                     └──► QUALITY_APPROVED ◄─┘
                                                │
                                                └──► REPORTED (versioned snapshot)
```

Phase 1 loads validated-from-source rows directly into `QUALITY_APPROVED` → `REPORTED` with an explicit `provenance_note = "source_as_published_unverified"`; the DQ report surfaces all warnings. This keeps Phase 1 honest while exercising the same state machine that Phase 2 HITL will use.

---

## 3. Config-Driven Sheet Mapping (Phase 1)

`dataset/column_mappings.yaml` (versioned, loaded into `config_version`) declares for each sheet:

```yaml
sheets:
  Birds:
    taxon_group: BIRDS
    canonical_name_field: F  # Species_Name_In_Publication
    fields:
      year:            [A]
      reference_code:  [B]
      rank:            [C]
      family:          [D]
      taxon_group:     [E]
      reported_name:   [F]
      accepted_name:   [G]   # header typo tolerated via alias list
      author:          [H]
      common_name_en:  [I]
      common_name_hi:  [J]
      vernacular_name: [K]
      country:         [M]
      admin1:          [N]
      admin2:          [P]
      site:            [R, S]
      lower_elevation: [U]
      upper_elevation: [V]
      latitude:        [W]
      longitude:       [X]
      conservation:    [AE]
    transforms:
      conservation: normalize_iucn_status
      admin1: resolve_geo_alias
      text: [trim, collapse_nbsp, fix_mojibake, null_if_na]
    dq_rules: [required_species_name, valid_country, valid_coordinate_pair, elevation_order]
```

Mapping capabilities required:
- Column resolution by **header alias list** and/or positional index for duplicated headers (e.g., `District` in `L` and `M`, `Discipline` in `C` and `D`, `Author` in `F` and `I`).
- Normalization: trim, NBSP → space, known mojibake repair (`QuÃ©l.` → `Quél.`, `Bangla_x0002_desh` → `Bangladesh`), `#N/A`/`NA`/empty → NULL, case-folded geo matching, elevation string → numeric, coordinate validation (decimal degrees, 0–90 / 0–180 ranges, DMS where present).
- Conservation status split: `status_code` (LC/NT/VU/CR/EN/DD/NE/Other) + `status_verbatim` (full original text, e.g. *"Critically Endangered (CR) B1 and B2 according to IUCN criteria"*). Never discard the verbatim text.
- Unknown populated columns: **ignored but reported** in the DQ report with sheet/column/non-null count, so nothing is silently lost.
- Geographic alias resolution draws on `dataset/Biodiversity_Geo_Master_Draft_For_Scientist_Validation.xlsx` (96 inventoried geographic headers, 92 structured tuples, 20 clarifications), seeded into `geo_country` / `geo_admin1` / `geo_admin2` only after scientist sign-off; `Boundary_Confidence` distinguishes 66 high-confidence tuples from 26 needing clarification.
- Idempotency: `raw_payload_hash` + `(batch_source, sheet, row)` yields a deterministic `occurrence_id`; re-ingesting the same file updates no rows.

---

## 4. Data Quality Rules (stored in `dq_rule`)

| Rule | Applies to | Severity | Action on failure |
|---|---|---|---|
| `required_species_name` | occurrence | error | Exclude from reporting; log issue |
| `valid_country_scope` | occurrence | error | Flag; exclude if outside India/Nepal/Bhutan until scope extended |
| `geo_master_match` | admin1/admin2 | warning | Keep verbatim text, flag for master-table curation |
| `valid_coordinate_pair` | lat/lon | warning | Store NULL coordinates, keep raw values in attributes, flag |
| `elevation_order` | lower/upper elevation | warning | Swap if inverted + flag, or null + flag |
| `iucn_status_parse` | conservation | info | Store verbatim with `code=UNPARSED`, flag |
| `year_in_range` | year | warning | Null out `#N/A` / impossible years, flag |
| `reference_id_present` | evidence | warning | Flag missing provenance |
| `duplicate_occurrence` | (species, geo, year, reference) | warning | Group duplicates, keep one primary + links |
| `encoding_artifact` | all text | info | Auto-repair known patterns, record original hash |

DQ rules are versioned; each `ingestion_batch` records the exact rule versions applied so historical reports remain reproducible.

---

## 5. Dashboard Design (Phase 1)

### 5.1 Information Architecture

| Page / View | Content |
|---|---|
| **Overview** | Header stats (records, species, taxon groups, countries, states/provinces, districts, publications), distribution charts (by group, country, conservation status), recent ingestion batch + DQ summary |
| **Geography Explorer** | Country → State/Province/UT → District drill-down; counts by taxon group; filterable species list per geography |
| **Taxa Browser** | Group → Family → Genus → Species tree; common/vernacular names; conservation badges |
| **Search & Filters** | Global text search + combined facet filters (country, admin1, admin2, group, status, elevation range, year, discipline, reference ID); results table with pagination |
| **Species Detail** | Accepted vs. reported name, author, full taxonomy, synonyms/common names, distribution (geo + altitude + coordinates), conservation status (code + verbatim), uses/ecological notes, **provenance card** (sheet, row, publication/reference ID, ingestion batch, DQ flags), source links (http/https only) |
| **Data Quality & Sources** | Batch history, DQ issue counts by rule, unmapped columns, downloadable DQ issue report |
| **How to Use (collapsible)** | Scope definition, source-as-published caveat (amber warning), data definitions, export guidance |

### 5.2 UI Standard Alignment (`opencode.md` §8–§9)

- Vanilla JS + CSS, Jinja2 initial render; no framework or build step.
- Dark/light theme via CSS custom properties + `localStorage` (`data-theme` attribute).
- Status dot (ready / busy / error / stale) driven by real health/ingestion state.
- Inline SVG icons only; responsive at 768px and 480px; loading indicators for async fetches.
- Safe rendering: `textContent` for dynamic text, URL allowlist for any external publication link, no inline event handlers, CSP header.
- No emoji, no external images; media placeholders until licensed images exist.

### 5.3 API Surface (Phase 1)

| Endpoint | Method | Auth | Payload | Response |
|---|---|---|---|---|
| `/` | GET | Public | — | Dashboard HTML |
| `/api/health` | GET | Public | — | `{"status":"ok","db":"ok","batch":…}` |
| `/api/overview` | GET | Public | — | Counts and distribution aggregates |
| `/api/geography` | GET | Public | `?country=&admin1=&admin2=` | Hierarchy + counts |
| `/api/taxa` | GET | Public | `?group=&family=&genus=` | Taxonomic tree + counts |
| `/api/occurrences` | GET | Public | `?q=&country=&admin1=&admin2=&group=&status=&min_elev=&max_elev=&year=&reference=&page=&page_size=` | Paginated filtered occurrence list |
| `/api/species/<id>` | GET | Public | — | Species detail + occurrences + provenance |
| `/api/dq/report` | GET | Public | `?batch=` | DQ summary and issues |
| `/api/export` | GET | Public | Same filters as `/api/occurrences`, `?format=csv\|json` | Downloadable export with provenance columns |

*All Phase 1 endpoints are read-only; `/api/*` returns `{"error": "..."}` with 4xx/5xx on invalid input.*

### 5.4 Forward-Compatible API Contracts (future phases)

| Endpoint | Method | Auth | Purpose |
|---|---|---|---|
| `/api/admin/sources`, `/api/admin/keywords` | GET/POST/PUT | curator/admin | Configure publication URLs and relevance keywords |
| `/api/admin/users` | GET/POST/PUT | admin | User access management |
| `/api/admin/dq-rules` | GET/POST/PUT | curator/admin | Versioned DQ rule management |
| `/api/review/queue` | GET | scientist/curator | Candidate records needing audit |
| `/api/review/<id>` | POST | scientist/curator | Approve / reject / edit with evidence and reason |
| `/api/publish` | POST | curator/admin | Promote approved records to a new reporting snapshot |
| `/api/observations` | POST | authenticated public (P4) | Citizen photo + GPS + elevation + taxon hint |
| `/api/species/match` | POST | public (P4) | Photo/geo/elevation similarity lookup |

---

## 6. Configuration Design

Single root `config.yaml` (workspace §7.3) plus versioned domain config in DB/files:

```yaml
app:
  name: Biodiversity Dashboard
  host: "0.0.0.0"
  port: 5000                  # published on host 6060 via docker-compose
  theme: auto
data:
  dataset_path: dataset/Him Biodiversity Data Sets.xlsx
  mappings_path: dataset/column_mappings.yaml
  geo_master_seed: dataset/Biodiversity_Geo_Master_Draft_For_Scientist_Validation.xlsx
  raw_store: mongodb          # future (P2): artifact store URI
  relational_db: postgresql   # day-one system of record (DDD-02)
scope:
  countries: [India, Nepal, Bhutan]
  include_groups: [Fishes, Mollusca, virus, Reptiles, Birds, Nematodes, Algae,
                   Insects, Fungi, Pteridophytes, Amphibians, Lichens, Annelids]
  exclude_groups: []          # virus kept as-is (DDD-14); label question CL-013
limits:
  page_size: 50
  export_max_rows: 10000
ingestion:                    # future phase
  sources: []
  keywords: []
  schedule_cron: "0 3 * * *"
  relevance_threshold: 0.6
ai:                           # pluggable LLM provider (DDD-16)
  provider: ollama            # ollama | openai_compatible
  base_url: "http://host.docker.internal:11434"
  generate_model: "llama3.1:8b"
  embed_model: "nomic-embed-text"
  temperature: 0.0
  timeout_s: 60
  prompt_templates: prompts.yaml
  # commercial_api_key_env: BIODIV_LLM_API_KEY  # only when provider switched
security:
  session_secret_env: BIODIV_SECRET_KEY
  rbac_enabled: false         # enabled in P2
integrity:
  error_log: structured_json
  self_healing: false         # enabled in P3
```

All user-modifiable config is mounted as a volume (never baked into the image; workspace §7.4).

---

## 7. Provenance, Traceability & Audit Design

- **Lineage chain:** `reporting.occurrence` → `quality.occurrence` → `publication_evidence` → `raw_row_ref` → `ingestion_batch` (file SHA-256) → `publication` (URL/DOI/reference code). For future scraped artifacts: → `artifact_id` (UUID) + blob SHA-256 + extracted evidence quote/page.
- **Immutable audit log:** `audit_event` is append-only (DB trigger denies UPDATE/DELETE for application roles); every mutation records actor, correlation ID, before/after JSON, and reason.
- **Temporal master data:** geography and status master rows use `valid_from`/`valid_to` rather than destructive renames, preserving historical correctness of old reports.
- **Reporting snapshots:** `report_version` identifies a published snapshot; old snapshots remain queryable/reproducible.
- **Data dictionary:** generated from relational schema comments + `dq_rule` catalog, stored in DB and exported as documentation.

---

## 8. Security Design

| Concern | Mitigation |
|---|---|
| Public data tampering | No write endpoints in Phase 1; only reporting-layer DB role granted to web app |
| SQL injection | Parameterized queries / ORM only; no string-concatenated SQL |
| XSS from scraped names/text | `textContent` / autoescaped Jinja2; http/https-only link allowlist; CSP |
| Auth & access (P2) | Signed session cookies or OIDC; RBAC roles; least-privilege service accounts; RLS separating raw/quality/reporting |
| Secrets | Environment variables / secret manager; never in repo or images |
| Malicious publications/files (P2) | Sandboxed parsers, file type + size limits, checksum verification, SSRF allowlist on fetch URLs, no arbitrary local file reads |
| Citizen privacy (P4) | EXIF stripping, coordinate fuzzing for sensitive taxa, consent flag, retention policy |
| Audit integrity | Append-only audit table, separate audit-writer role, regular backup + restore test |

---

## 9. Future Pipeline Contracts (design placeholders)

### 9.1 Publication Ingestion → Quality Layer

```
source_config(URLs, keywords, schedule)
   → discover(candidate URL, keyword relevance score, evidence)
   → download(blob → artifact_id, sha256, license, robots check)
   → extract(candidate facts + quotes + optional images)
   → raw store (MongoDB metadata + MinIO/S3 blobs)
   → quality layer (insert candidates with validation_status=PENDING, DQ run)
   → HITL review queue → APPROVED/REJECTED/EDITED (audited)
   → publish(new report_version) → reporting layer → dashboard & downstream
```

Each step writes a `correlation_id` so one publication is traceable end to end.

### 9.2 Mobile Observations → Quality Layer

`POST /api/observations` creates an `artifact_id` for the photo, stores sanitized EXIF + GPS + elevation, computes candidate matches from reporting-layer species/media, and inserts an `origin_type=citizen` occurrence with `validation_status=PENDING`. Verified contributions award points via `user_points` ledger rows (auditable, no self-award).

---

## 10. Integrity, CI/CD & Self-Healing Design (P3)

- **CI gates:** migration dry-run + schema lint; DQ rule suite on a golden fixture; contract tests for all API routes; frontend syntax + safe-link checks; dependency and image vulnerability scan;SBOM; smoke compose deploy + `/api/health` assertion.
- **CD:** forward-only versioned migrations; pre-migration DB backup; deploy reporting layer atomically (swap pointer to new `report_version`); health gate; automatic rollback on failed health/DQ gate.
- **Self-healing loop:** structured error log (`error_code`, `severity`, `correlation_id`, `entity_id`) → classifier → bounded action runbook:
  - transient fetch/DB error → retry with exponential backoff + jitter;
  - worker crash/unhealthy → orchestrator restart, quarantine in-flight batch;
  - DQ failure rate above threshold → halt batch, mark `QUARANTINED`, alert curator;
  - migration/health failure → rollback to previous image + snapshot;
  - retries exhausted or unknown error → dead-letter queue + human escalation.
- **Invariant:** automation can repair *mechanics*, never scientific validity; approval always requires an identified scientist/curator.

---

## 11. Open Design Decisions

See `04_Decisions.md` for the ADR register and `05_Roadmap_and_Open_Questions.md` for decisions requiring user input before development begins.
