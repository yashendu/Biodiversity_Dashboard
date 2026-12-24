# Biodiversity Dashboard — Roadmap & Open Questions

*Sequencing from the Phase 1 dashboard to the full governed framework. No development begins until the open decisions below are confirmed.*

---

## 1. Phased Roadmap

| Phase | Theme | Deliverables | Depends on |
|---|---|---|---|
| **P1** | Public dashboard from supplied Excel | Scientist-validated geographic master (`Geo_Master` + `Exceptions_Clarifications` + `To_Do`); canonical schema + master tables + `column_mappings.yaml`; idempotent ingest + DQ report; reporting snapshots; Flask + vanilla JS dashboard (overview, geography, taxa, search/filters, species detail, provenance, exports, "How to Use"); tests; Docker deployment on port 6060; workspace onboarding (root `README.md`, `changelog.md`, product doc, regression tests) | Scientist validation TD-001..TD-011 |
| **P2** | Admin, publication ingestion & HITL | Auth/RBAC + admin panel; configurable source URLs + keywords; relevance scorer; periodic downloader; MongoDB + object-store artifact zone; extraction into quality layer (pluggable Ollama/commercial LLM); scientist review queue; DQ rule editor; publishing workflow | P1 data model validated on real data; Q4–Q5 |
| **P3** | Governance hardening & self-healing CI/CD | Full audit/traceability controls, RLS, backup/restore drills; CI/CD with migration/DQ/contract/security gates; structured error logs, error classifier, bounded self-healing runbooks, dead-letter escalation | P2 |
| **P4** | Mobile citizen-science companion | Mobile API (`observations`, `species/match`); photo + GPS + elevation capture; EXIF sanitization and sensitive-species coordinate fuzzing; moderation into quality layer; points/levels ledger and anti-abuse controls | P2/P3, Q7 |

Each phase closes with a demo, regression suite pass, `changelog.md` entries, and updated product documentation.

---

## 2. Phase 1 Milestones (proposed order)

1. **Scope & mapping freeze** — circulate `dataset/Biodiversity_Geo_Master_Draft_For_Scientist_Validation.xlsx` to scientists, collect validated `Geo_Master` rows and answers to `CL-001..CL-020`, then finalize `column_mappings.yaml` against all 13 sheets (including `virus` as-is).
2. **Data backbone** — migrations for master/quality/reporting/audit tables; geographic and status master seed lists; ingest job + DQ engine + DQ report on the supplied workbook.
3. **Read API** — `/api/health`, `/api/overview`, `/api/geography`, `/api/taxa`, `/api/occurrences`, `/api/species/<id>`, `/api/dq/report`, `/api/export` with contract tests.
4. **Dashboard UI** — overview, geography/taxa explorers, faceted search, species detail with provenance, DQ panel, theme, exports, safe-link handling.
5. **Packaging & onboarding** — Dockerfile, compose, config.yaml, README, workspace product documentation + regression tests, changelog entry, end-to-end smoke test.

---

## 3. Decisions Confirmed

| # | Decision | Source |
|---|---|---|
| Q1 | Prepare a Country / State / Region / District master covering every geographic header in the sample file; start only with boundaries fully understood from the dataset; document all exceptions and questions for scientists in an xlsx; maintain a To Do list. | `dataset/Biodiversity_Geo_Master_Draft_For_Scientist_Validation.xlsx` (5 sheets: `Read_Me`, `Geo_Master` 92 rows, `Geo_Header_Inventory` 96 rows, `Exceptions_Clarifications` CL-001..CL-020, `To_Do` TD-001..TD-021) |
| Q2 | Keep the `virus` sheet **as-is** (displayed like other groups); add a clarification question on its public label/scope. | `CL-013` |
| Q3 | Use scalable components from day one where there is no performance risk or other concern; **open-source, reliable tech only** to keep cost low; **locally hosted LLM** by default with a configurable switch to a commercial API later. | `04_Decisions.md` DDD-02, DDD-15, DDD-16 |
| Q4 | Host port **6060** — verified free (no listener, no HTTP response). | `03_Architecture.md` §3.1, `02_Design.md` §6 |

---

## 4. Open Questions for Scientists / Future Phases

All Phase 1 geographic, mapping, and data-semantics questions are tracked as **CL-001..CL-020** in `Exceptions_Clarifications` of the validation workbook, with action items **TD-001..TD-021** in `To_Do`. Highlights:

- **CL-001 / TD-001–002:** Authoritative Himalayan scope (in-scope admin1 list) and scientist sign-off on `Geo_Master` (66 high-confidence tuples, 26 needing clarification).
- **CL-003–CL-007:** Nepal province–district assignments, Indian state spellings/Ladakh, `Region` taxonomy (physiographic vs locality), canonical district spellings, Bhutan dzongkhag granularity.
- **CL-008–CL-012:** Duplicate geographic headers (`District`, `Discipline`, `Author`, `Family`), `#N/A` sentinels, mojibake repair, protected-area/locality hierarchy, free-text distribution columns.
- **CL-013:** Public label/long-term scope of the `virus` sheet (kept as-is meanwhile).
- **CL-014–CL-019:** Taxonomic authorities, conservation status vocabulary, elevation units/ranges, coordinate formats, year semantics, publication lookup table for reference IDs.
- **CL-020:** Scientist return/sign-off workflow and target date.

Deferred to later phases:
- **Q5 — Taxonomic & conservation authorities for future harmonization:** GBIF / Catalogue of Life + IUCN Red List + WPA 1972 + CITES? Phase 1 uses source-provided accepted names and verbatim statuses.
- **Q6 — Publication ingestion policy (P2):** Permitted repositories/publishers, licenses, keyword/region relevance rules.
- **Q7 — Mobile app & gamification policy (P4):** Registration requirement, sensitive-species coordinate protection, verification threshold for points/levels.
- **Q8 — Documentation placement:** Mirror a condensed product doc to root `product_documentation/biodiversity_dashboard.md` and add a row to `regression_tests/README.md` at Phase 1 onboarding **(recommended: yes)**.

---

## 5. Pitfalls to Watch (Open-Source-Only + Local LLM)

Summarized from `04_Decisions.md` DDD-15 / DDD-16:
1. **No vendor SLA** → own monitoring, backups, restore drills, bounded self-healing.
2. **Self-hosting TCO** → keep component count lean; defer MongoDB/MinIO to P2.
3. **Licence & model-term compliance** → audit dependencies/model licences, maintain SBOM.
4. **Security currency** → pin/update images, CI vulnerability scans.
5. **Local LLM quality/latency & drift** → structured-output validation, timeouts, deterministic decoding, record provider/model/prompt versions per candidate; no auto-approval of scientific content.
6. **Commercial switch cost/privacy** → explicit approval before sending publication text/images off-host; secrets in env/secret store; versioned embedding model IDs to avoid mixing incompatible vectors.

---

## 6. Alignment with Workspace Standards (`opencode.md`)

| Standard | Status |
|---|---|
| §1 Workspace guardrails | All files strictly under `~/lab/aiprojects/Biodiversity-dashboard` |
| §2 Initialization (README + opencode.md read) | Completed |
| §3 Directory cataloging | Root `README.md` entry deferred to Phase 1 development (per "no development now") |
| §4 Strict changelog enforcement | No code changed; no changelog entry yet. Every future code change will append a row using live `date '+%Y-%m-%d %H:%M'` IST |
| §5 Product documentation | These five documents form the authoritative design; condensed root product doc planned at Phase 1 onboarding |
| §6 Regression testing | `regression_tests/test_biodiversity_dashboard.md` planned in Phase 1 |
| §7–§9 Project/frontend/content standards | Reflected in `02_Design.md` §5.2, §6 and `03_Architecture.md` §3–§4 |
| §14 New product onboarding | Full checklist executed at start of Phase 1 development |
