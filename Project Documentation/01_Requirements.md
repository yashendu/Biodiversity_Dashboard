# Biodiversity Dashboard — Requirements

*Himalayan flora & fauna diversity discovery platform — authoritative baseline for phased design and delivery.*

## 1. Product Vision & Scope

A web-hosted dashboard that gives any public user structured, traceable information about flora and fauna diversity across Himalayan states and districts, including **India, Nepal, and Bhutan**. Phase 1 is a **read-only dashboard built from the supplied Excel dataset** (`dataset/Him Biodiversity Data Sets.xlsx`). The platform is designed from day one for a much larger future framework: automated scientific-publication ingestion, human-in-the-loop (HITL) scientific validation, relational data governance, CI/CD with bounded self-healing, and eventually a citizen-science mobile app.

**Non-goals for Phase 1:** user accounts/admin panel, automated scraping, publication downloading, scientist review workflow, mobile app, gamification. These are specified here as future requirements so that Phase 1 data structures and interfaces do not block them.

### Dataset Baseline (measured, not assumed)

| Property | Observed |
|---|---|
| File | `dataset/Him Biodiversity Data Sets.xlsx` (82,515 bytes) |
| Sheets | 13 taxon groups: Fishes, Mollusca, virus, Reptiles, Birds, Nematodes, Algae, Insects, Fungi, Pteridophytes, Amphibians, Lichens, Annelids |
| Volume | 215 data rows total (13–19 per sheet) |
| Columns | 25–71 populated/blank columns per sheet; no shared schema |
| Geography | India (states/UTs incl. Himalayan & NE states), Nepal (provinces: Bagmati, Koshi, Lumbini, Madhesh, Sudurpashchim), Bhutan (often placed in the State column) |
| Provenance | Publication/reference IDs present in most sheets (`NMHS-DB_RP-*`, short codes such as `CQXSW5YK`) |
| Data quality issues | Duplicate header names (`District`, `Discipline`, `Author`), header typos (`Accepted_Nmae_After Taxonomic Hrmoization`, `Altitude (eters)`, `Taxanomic source`, `Lattitude`), `#N/A` sentinels, mojibake (`QuÃ©l.`, `Bangla_x0002_desh`, NBSP), mixed-case district names, free-text/inconsistent conservation statuses (`LC`, `Least concerned`, `Critically Endangered (CR) B1 and B2 ...`, invasive-species notes), sparse latitude/longitude/altitude, blank trailing columns |

This baseline drives the requirement for **config-driven column mapping** and a **canonical model with a visible data-quality report** rather than a dashboard hardwired to 13 bespoke sheet readers.

---

## 2. Functional Requirements

### FR-P1 — Phase 1: Public Dashboard (build now)

| ID | Requirement |
|---|---|
| FR-P1-01 | Ingest all 13 sheets from the supplied Excel file into a canonical, queryable dataset without losing any original value (raw values retained alongside normalized values). |
| FR-P1-02 | Provide a config-driven mapping from heterogeneous sheet columns to canonical fields (aliases, transformations, severity, ignore rules) so new sheets/columns are added via configuration, not code changes. |
| FR-P1-03 | Maintain relational **master tables** for geography (country → state/province/UT → district), taxon group, taxonomic rank, conservation status, discipline, and publication/reference. Geographic boundaries are drawn from the structured columns of the supplied workbook into a draft master (`dataset/Biodiversity_Geo_Master_Draft_For_Scientist_Validation.xlsx`, 92 tuples, 96 geographic header inventories, 20 clarifications, 21 To Do actions) and frozen into DB seed data **only after scientist validation**. |
| FR-P1-04 | Support geography browsing/drill-down: Country → State/Province/UT → District, including India, Nepal, and Bhutan; display species/record counts at each level. |
| FR-P1-05 | Support taxon browsing/drill-down: taxon group → family → genus → species, with reported name, accepted/harmonized name, author, common/vernacular names, synonyms, and rank. |
| FR-P1-06 | Provide global search across species names, common names, families, districts, and reference IDs. |
| FR-P1-07 | Support combined filters: country, state/province, district, taxon group, conservation status, elevation band, year, discipline, and publication/reference ID. |
| FR-P1-08 | Show a species/occurrence detail view with taxonomic hierarchy, geography, elevation/altitude ranges, coordinates (when valid), conservation status (normalized code + verbatim source text), uses/ecological notes, and **source provenance** (sheet, row, reference/publication ID, ingestion batch). |
| FR-P1-09 | Show overview summary views: record counts by taxon group, country, state/province, conservation status, and publication coverage. |
| FR-P1-10 | Provide data export (CSV and JSON) of the currently filtered view, with provenance columns included. |
| FR-P1-11 | Produce a **data-quality report** at ingestion (unmapped columns, `#N/A`/null rates, invalid coordinates/elevations, unmatched geography, conflicting statuses, encoding artifacts) so known gaps are transparent, not silently dropped. |
| FR-P1-12 | Present a collapsible "How to Use" section with a warning-styled note that Phase 1 reflects source publications as provided and is **not** a scientist-validated checklist (workspace standard §9.3). |
| FR-P1-13 | Follow the workspace frontend standard: vanilla JS + CSS, Jinja2 initial render, dark/light theme with `localStorage` persistence, inline SVG icons, responsive 768px/480px breakpoints, safe DOM rendering (`textContent`, http/https-only links), no external image hotlinking (§8, §9). |

### FR-P2 — Publication Ingestion & HITL Validation (future, design-ready)

| ID | Requirement |
|---|---|
| FR-P2-01 | Admin panel with authenticated user access, roles, and permissions (public / scientist / curator / admin). |
| FR-P2-02 | Configurable publication sources: URLs, feed/sitemap patterns, crawl scope, keywords, languages, and schedule. |
| FR-P2-03 | Relevance determination per discovered publication against configured keywords and scope rules, with the relevance decision and evidence recorded. |
| FR-P2-04 | Periodic download and storage of publication files (PDF/HTML) and associated images in a **non-relational artifact store**, each assigned a unique immutable ID, content hash, source URL, fetch timestamp, and provenance metadata. |
| FR-P2-05 | Extract candidate species/occurrence facts from artifacts into a **relational quality layer**; every candidate carries lineage to its artifact ID and extracted evidence quotes/locations. |
| FR-P2-06 | Enforce configurable, versioned **data-quality rules** in the relational DB (schema constraints, controlled vocabularies, geo/taxonomic lookups, coordinate/elevation bounds, duplicate detection, evidence-quote presence). |
| FR-P2-07 | Provide a scientist HITL review queue with approve / reject / edit / request-more-evidence actions; all edits are audited with before/after diffs, reviewer identity, and timestamps. |
| FR-P2-08 | Promote only approved records into a separate **reporting layer** consumed by the dashboard and downstream systems; promotion is versioned and repeatable without overwriting history. |

### FR-P3 — Governance, Integrity & Self-Healing CI/CD (future, design-ready)

| ID | Requirement |
|---|---|
| FR-P3-01 | Maintain data definitions, canonical schema, master tables, and DQ rules **inside the relational database**, versioned and auditable. |
| FR-P3-02 | Guarantee traceability (reporting fact → quality record → artifact ID → source publication → raw file hash) and append-only auditability of every state change. |
| FR-P3-03 | Enforce database security: least-privilege roles, row-level separation between raw/quality/reporting, encryption at rest/in transit, backup & restore verification, and PII minimization. |
| FR-P3-04 | CI integrity gates: schema migration validation, DQ rule tests against fixtures, API contract tests, dependency/image scanning, and smoke deployment tests. |
| FR-P3-05 | CD with forward-only migrations, pre-deployment backup, health-gated rollout, and rollback on failed checks. |
| FR-P3-06 | Bounded self-healing driven by structured error logs and action runbooks: classify error → retry/requeue with backoff, restart failed workers, quarantine bad batches, dead-letter after threshold, escalate to humans. Self-healing **never** auto-approves scientific content. |

### FR-P4 — Mobile Citizen-Science Companion (future, design-ready)

| ID | Requirement |
|---|---|
| FR-P4-01 | Public mobile app to browse the same reporting-layer catalog (offline-capable read cache desirable). |
| FR-P4-02 | Capture a new or existing species/flora/fauna finding with photo, GPS coordinates, elevation, timestamp, and optional notes. |
| FR-P4-03 | Match a captured photo + location + elevation against existing species records and reference images; show what is already known or let the user propose a new finding. |
| FR-P4-04 | Route user-submitted findings into the same quality/HITL layer as publication-derived data, with full provenance to the observer and media artifact. |
| FR-P4-05 | Gamification: points/levels for verified contributions, with abuse controls and no points for unverified submissions. |
| FR-P4-06 | Privacy/safety: strip photo EXIF, protect precise coordinates for sensitive species, consent and moderation controls. |

---

## 3. Non-Functional Requirements

| ID | Area | Requirement |
|---|---|---|
| NFR-01 | Configurability | Source mappings, geographic scope, keywords, DQ rules, and display options are configuration/data-driven; new taxon sheets or publications require no application redeploy where practical. |
| NFR-02 | Extensibility | Four separable layers (acquisition → raw store → quality DB → reporting DB → presentation) with stable contracts so each can evolve independently. |
| NFR-03 | Data integrity | No silent data loss; raw source row retained; idempotent ingestion (re-running the same batch produces the same canonical IDs); deterministic content hashing. |
| NFR-04 | Auditability | Every create/update/delete/promotion produces an immutable audit entry with actor, timestamp, correlation ID, and reason. |
| NFR-05 | Security | RBAC, least-privilege service accounts, parameterized queries, CSRF/CSP where applicable, safe frontend rendering, secrets outside source control. |
| NFR-06 | Performance | Phase 1 dashboard page and filtered API responses target < 1 s on the 215-row baseline; design must scale to millions of occurrence records via indexed relational tables and materialized reporting views. |
| NFR-07 | Availability & recovery | Health endpoints, automated backups of relational DBs, documented restore drill, bounded self-healing for transient infrastructure failures. |
| NFR-08 | Portability | Containerized deployment (`docker compose` for local/Phase 1; composable for orchestration later); no vendor-proprietary SQL in core schema. |
| NFR-09 | Compliance | Respect publication licenses, robots.txt, and rate limits; attribute every displayed fact to its source; image rights checked before publishing photos. |
| NFR-10 | Observability | Structured JSON logs with correlation IDs, ingestion/DQ/promotion metrics, and health status visible to operators. |
| NFR-11 | Workspace consistency | Align with `opencode.md`: README catalog, `changelog.md`, product documentation, regression tests, standard project layout, Flask + vanilla JS UI, Docker conventions. |
| NFR-12 | Open-source & low cost | Use only mature, reliable **open-source** components to keep licensing/infrastructure costs low (see `04_Decisions.md` DDD-15 for pitfalls and mitigations). |
| NFR-13 | Configurable AI provider | AI-assisted relevance/extraction uses a provider-agnostic interface; **locally hosted LLM (Ollama)** by default, switchable to a commercial API via config/credentials only (DDD-16). Every AI-derived candidate records provider, model, version, prompt version, and parameters for auditability. |

---

## 4. Personas & Use Cases

| Persona | Phase | Primary goal |
|---|---|---|
| Public visitor / student / researcher | P1, P4 | Explore species diversity by region and taxon; find what is known about a species and its source |
| Scientist / taxonomist | P2, P4 | Audit extracted publication facts, correct taxonomy/geography, approve or reject evidence |
| Data curator / admin | P2, P3 | Configure sources/keywords/DQ rules, monitor pipelines, manage users and releases |
| Citizen scientist | P4 | Photograph an organism, discover if it is known, submit a verified-quality observation, earn points |

---

## 5. Scope Boundaries & Assumptions

- **Phase 1 is a curated read-only publication of supplied data**, not a live fact-checking authority; provenance and DQ caveats are displayed.
- **"Himalayan states and districts"** requires scientist sign-off on the geographic master (`dataset/Biodiversity_Geo_Master_Draft_For_Scientist_Validation.xlsx`); the draft covers only boundaries with complete understanding from the supplied dataset and lists all exceptions as clarifications.
- **The `virus` sheet is kept as-is** in Phase 1 (displayed like the other 12 groups per user direction); its public label and long-term scope are asked as `CL-013` in the clarifications sheet.
- **Speciesparse/taxonomic harmonization** in Phase 1 uses the accepted names already present in the source where available; external taxonomic backbones (GBIF/CoL/IUCN) are deferred to a future phase.
- **Images** exist as a column in some sheets (e.g. Reptiles `Images`) but are not populated in the current file; the artifact-store design accommodates them from the start.

---

## 6. Traceability to Design & Architecture

| Requirement group | Detailed design | Architecture |
|---|---|---|
| FR-P1-01..03, FR-P1-11 | `02_Design.md` §3–§5 | `03_Architecture.md` §2 |
| FR-P1-04..10, FR-P1-12..13 | `02_Design.md` §6–§8 | `03_Architecture.md` §2–§3 |
| FR-P2-01..08 | `02_Design.md` §5, §9 | `03_Architecture.md` §2, §5–§6 |
| FR-P3-01..06 | `02_Design.md` §5, §10 | `03_Architecture.md` §4, §7–§8 |
| FR-P4-01..06 | `02_Design.md` §9, §11 | `03_Architecture.md` §9 |
