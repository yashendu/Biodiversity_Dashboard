-- Canonical relational schema (PostgreSQL primary; SQLite offline prototype via placeholders).
-- Placeholder tokens are substituted by app/db.py before execution.

CREATE TABLE IF NOT EXISTS {q}ingestion_batch (
    batch_id            TEXT PRIMARY KEY,
    source_file         TEXT NOT NULL,
    source_sha256       TEXT NOT NULL,
    config_version      TEXT NOT NULL,
    rules_version       TEXT NOT NULL,
    raw_dir             TEXT NOT NULL,
    started_at          {ts} NOT NULL,
    finished_at         {ts},
    total_rows          INTEGER NOT NULL DEFAULT 0,
    reported_rows       INTEGER NOT NULL DEFAULT 0,
    dq_issue_count      INTEGER NOT NULL DEFAULT 0,
    status              TEXT NOT NULL,
    operator            TEXT NOT NULL DEFAULT 'prototype-ingest'
);

CREATE TABLE IF NOT EXISTS {q}config_version (
    config_key          TEXT NOT NULL,
    version             TEXT NOT NULL,
    content_sha256      TEXT NOT NULL,
    loaded_at           {ts} NOT NULL,
    PRIMARY KEY (config_key, version)
);

CREATE TABLE IF NOT EXISTS {q}geo_country (
    country_id          {serial} PRIMARY KEY,
    code                TEXT NOT NULL UNIQUE,
    name                TEXT NOT NULL UNIQUE,
    in_scope            {bool} NOT NULL DEFAULT {bool_true},
    valid_from          TEXT,
    valid_to            TEXT
);

CREATE TABLE IF NOT EXISTS {q}geo_admin1 (
    admin1_id           {serial} PRIMARY KEY,
    country_id          INTEGER NOT NULL REFERENCES {q}geo_country(country_id),
    name                TEXT NOT NULL,
    admin1_type         TEXT NOT NULL,
    aliases             {json} NOT NULL DEFAULT '[]',
    valid_from          TEXT,
    valid_to            TEXT,
    UNIQUE (country_id, name)
);

CREATE TABLE IF NOT EXISTS {q}geo_admin2 (
    admin2_id           {serial} PRIMARY KEY,
    admin1_id           INTEGER NOT NULL REFERENCES {q}geo_admin1(admin1_id),
    name                TEXT NOT NULL,
    aliases             {json} NOT NULL DEFAULT '[]',
    confidence          TEXT,
    validation_status   TEXT,
    clarification_ids   TEXT,
    UNIQUE (admin1_id, name)
);

CREATE TABLE IF NOT EXISTS {q}taxon_group (
    group_id            {serial} PRIMARY KEY,
    code                TEXT NOT NULL UNIQUE,
    name                TEXT NOT NULL UNIQUE,
    flora_fauna         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS {q}taxon_rank (
    rank_id             {serial} PRIMARY KEY,
    canonical_rank      TEXT NOT NULL UNIQUE,
    aliases             {json} NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS {q}conservation_status (
    status_id           {serial} PRIMARY KEY,
    code                TEXT NOT NULL UNIQUE,
    label               TEXT NOT NULL,
    patterns            {json} NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS {q}discipline (
    discipline_id       {serial} PRIMARY KEY,
    name                TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS {q}publication (
    publication_id      {serial} PRIMARY KEY,
    reference_code      TEXT NOT NULL UNIQUE,
    title               TEXT,
    url                 TEXT,
    source_type         TEXT NOT NULL DEFAULT 'publication_as_cited'
);

CREATE TABLE IF NOT EXISTS {q}dq_rule (
    rule_id             TEXT PRIMARY KEY,
    name                TEXT NOT NULL,
    severity            TEXT NOT NULL,
    action              TEXT NOT NULL,
    description         TEXT NOT NULL,
    version             TEXT NOT NULL,
    active              {bool} NOT NULL DEFAULT {bool_true}
);

CREATE TABLE IF NOT EXISTS {q}species (
    species_id          TEXT PRIMARY KEY,
    group_id            INTEGER NOT NULL REFERENCES {q}taxon_group(group_id),
    reported_name       TEXT NOT NULL,
    accepted_name       TEXT,
    author              TEXT,
    rank                TEXT,
    family              TEXT,
    genus               TEXT,
    class_name          TEXT,
    order_name          TEXT,
    phylum              TEXT,
    kingdom             TEXT,
    synonyms            TEXT,
    common_name_en      TEXT,
    common_name_hi      TEXT,
    vernacular_name     TEXT,
    created_at          {ts} NOT NULL,
    updated_at          {ts} NOT NULL
);

CREATE TABLE IF NOT EXISTS {q}occurrence (
    occurrence_id       TEXT PRIMARY KEY,
    species_id          TEXT NOT NULL REFERENCES {q}species(species_id),
    batch_id            TEXT NOT NULL REFERENCES {q}ingestion_batch(batch_id),
    source_sheet        TEXT NOT NULL,
    source_row          INTEGER NOT NULL,
    reference_code      TEXT,
    year                INTEGER,
    country             TEXT,
    admin1              TEXT,
    admin2              TEXT,
    region              TEXT,
    in_himalayan_scope  {bool} NOT NULL DEFAULT {bool_false},
    protected_area      TEXT,
    location            TEXT,
    altitude_m          DOUBLE PRECISION,
    lower_elevation_m   DOUBLE PRECISION,
    upper_elevation_m   DOUBLE PRECISION,
    latitude            DOUBLE PRECISION,
    longitude           DOUBLE PRECISION,
    latitude_raw        TEXT,
    longitude_raw       TEXT,
    conservation_code   TEXT,
    conservation_status_raw TEXT,
    population_trend    TEXT,
    cites_category      TEXT,
    wpa1972             TEXT,
    habitat             TEXT,
    life_form           TEXT,
    uses                TEXT,
    remarks             TEXT,
    methodology         TEXT,
    results             TEXT,
    recommendation      TEXT,
    endemic_alien       TEXT,
    distribution_note   TEXT,
    raw_payload_hash    TEXT NOT NULL,
    validation_status   TEXT NOT NULL,
    provenance_note     TEXT NOT NULL,
    UNIQUE (batch_id, source_sheet, source_row)
);

CREATE INDEX IF NOT EXISTS idx_occurrence_geo ON {q}occurrence(country, admin1, admin2);
CREATE INDEX IF NOT EXISTS idx_occurrence_species ON {q}occurrence(species_id);
CREATE INDEX IF NOT EXISTS idx_occurrence_ref ON {q}occurrence(reference_code);

CREATE TABLE IF NOT EXISTS {q}occurrence_attribute (
    occurrence_id       TEXT NOT NULL REFERENCES {q}occurrence(occurrence_id),
    attribute_key       TEXT NOT NULL,
    attribute_value     TEXT NOT NULL,
    PRIMARY KEY (occurrence_id, attribute_key)
);

CREATE TABLE IF NOT EXISTS {q}raw_row_ref (
    occurrence_id       TEXT NOT NULL REFERENCES {q}occurrence(occurrence_id),
    batch_id            TEXT NOT NULL,
    source_sheet        TEXT NOT NULL,
    source_row          INTEGER NOT NULL,
    raw_payload_hash    TEXT NOT NULL,
    raw_json_path       TEXT NOT NULL,
    UNIQUE (batch_id, source_sheet, source_row)
);

CREATE TABLE IF NOT EXISTS {q}dq_run (
    run_id              {serial} PRIMARY KEY,
    batch_id            TEXT NOT NULL REFERENCES {q}ingestion_batch(batch_id),
    rule_id             TEXT NOT NULL REFERENCES {q}dq_rule(rule_id),
    rows_checked        INTEGER NOT NULL DEFAULT 0,
    issues_count        INTEGER NOT NULL DEFAULT 0,
    rule_version        TEXT NOT NULL,
    executed_at         {ts} NOT NULL,
    UNIQUE (batch_id, rule_id)
);

CREATE TABLE IF NOT EXISTS {q}dq_issue (
    issue_id            {serial} PRIMARY KEY,
    batch_id            TEXT NOT NULL,
    run_id              INTEGER,
    rule_id             TEXT NOT NULL,
    occurrence_id       TEXT,
    source_sheet        TEXT,
    source_row          INTEGER,
    field               TEXT,
    observed_value      TEXT,
    message             TEXT NOT NULL,
    clarification_id    TEXT,
    resolution_status   TEXT NOT NULL DEFAULT 'open',
    created_at          {ts} NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_dq_issue_batch ON {q}dq_issue(batch_id, rule_id);

CREATE TABLE IF NOT EXISTS {a}audit_event (
    event_id            {serial} PRIMARY KEY,
    occurred_at         {ts} NOT NULL,
    actor               TEXT NOT NULL,
    action              TEXT NOT NULL,
    entity_type         TEXT NOT NULL,
    entity_id           TEXT NOT NULL,
    before_json         {json},
    after_json          {json},
    correlation_id      TEXT NOT NULL,
    reason              TEXT
);

{audit_trigger}

CREATE TABLE IF NOT EXISTS {r}report_snapshot (
    report_version      TEXT PRIMARY KEY,
    batch_id            TEXT NOT NULL,
    published_at        {ts} NOT NULL,
    published_by        TEXT NOT NULL,
    record_count        INTEGER NOT NULL,
    dq_warning_count    INTEGER NOT NULL DEFAULT 0,
    dq_error_count      INTEGER NOT NULL DEFAULT 0,
    notes               TEXT
);

CREATE TABLE IF NOT EXISTS {r}report_occurrence (
    report_version      TEXT NOT NULL REFERENCES {r}report_snapshot(report_version),
    occurrence_id       TEXT NOT NULL,
    species_id          TEXT NOT NULL,
    reported_name       TEXT NOT NULL,
    accepted_name       TEXT,
    author              TEXT,
    taxon_group         TEXT NOT NULL,
    rank                TEXT,
    family              TEXT,
    genus               TEXT,
    country             TEXT,
    admin1              TEXT,
    admin2              TEXT,
    region              TEXT,
    in_himalayan_scope  {bool} NOT NULL DEFAULT {bool_false},
    year                INTEGER,
    conservation_code   TEXT,
    conservation_status_raw TEXT,
    altitude_m          DOUBLE PRECISION,
    lower_elevation_m   DOUBLE PRECISION,
    upper_elevation_m   DOUBLE PRECISION,
    latitude            DOUBLE PRECISION,
    longitude           DOUBLE PRECISION,
    protected_area      TEXT,
    location            TEXT,
    distribution_note   TEXT,
    habitat             TEXT,
    life_form           TEXT,
    uses                TEXT,
    remarks             TEXT,
    reference_code      TEXT,
    source_sheet        TEXT NOT NULL,
    source_row          INTEGER NOT NULL,
    provenance_note     TEXT NOT NULL,
    PRIMARY KEY (report_version, occurrence_id)
);

CREATE TABLE IF NOT EXISTS {r}report_occurrence_attribute (
    report_version      TEXT NOT NULL REFERENCES {r}report_snapshot(report_version),
    occurrence_id       TEXT NOT NULL,
    attribute_key       TEXT NOT NULL,
    attribute_value     TEXT NOT NULL,
    PRIMARY KEY (report_version, occurrence_id, attribute_key)
);

CREATE TABLE IF NOT EXISTS {r}report_dq_issue (
    report_version      TEXT NOT NULL REFERENCES {r}report_snapshot(report_version),
    issue_id            INTEGER NOT NULL,
    rule_id             TEXT NOT NULL,
    severity            TEXT NOT NULL,
    occurrence_id       TEXT,
    source_sheet        TEXT,
    source_row          INTEGER,
    field               TEXT,
    observed_value      TEXT,
    message             TEXT NOT NULL,
    clarification_id    TEXT,
    created_at          {ts} NOT NULL,
    PRIMARY KEY (report_version, issue_id)
);

CREATE INDEX IF NOT EXISTS idx_report_dq_rule ON {r}report_dq_issue(report_version, rule_id);

CREATE INDEX IF NOT EXISTS idx_report_occ_geo ON {r}report_occurrence(report_version, country, admin1, admin2);
CREATE INDEX IF NOT EXISTS idx_report_occ_group ON {r}report_occurrence(report_version, taxon_group);

CREATE TABLE IF NOT EXISTS {r}report_species (
    report_version      TEXT NOT NULL REFERENCES {r}report_snapshot(report_version),
    species_id          TEXT NOT NULL,
    taxon_group         TEXT NOT NULL,
    reported_name       TEXT NOT NULL,
    accepted_name       TEXT,
    author              TEXT,
    rank                TEXT,
    family              TEXT,
    genus               TEXT,
    synonyms            TEXT,
    common_name_en      TEXT,
    common_name_hi      TEXT,
    vernacular_name     TEXT,
    occurrence_count    INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (report_version, species_id)
);
