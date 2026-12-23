CREATE TABLE scenarios (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code text NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    query text NOT NULL,
    query_type text,
    target text,
    constraint_text text,
    city text NOT NULL,
    UNIQUE (code, version)
);

CREATE TABLE crawl_batches (
    id text PRIMARY KEY,
    source text NOT NULL CHECK (source IN ('archive', 'parser')),
    collection_date date NOT NULL,
    slice text NOT NULL
);

CREATE TABLE crawl_jobs (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    batch_id text NOT NULL REFERENCES crawl_batches,
    scenario_id bigint NOT NULL REFERENCES scenarios,
    platform text NOT NULL,
    status text NOT NULL DEFAULT 'unknown'
        CHECK (status IN ('pending', 'ok', 'empty', 'load_error', 'parse_error', 'unknown')),
    selected_run_id text,
    UNIQUE (batch_id, scenario_id, platform)
);

CREATE TABLE search_runs (
    id text PRIMARY KEY,
    job_id bigint NOT NULL REFERENCES crawl_jobs,
    collected_at timestamptz NOT NULL,
    entered_query text,
    filters jsonb,
    url text,
    source_path text,
    status text NOT NULL CHECK (status IN ('ok', 'empty', 'load_error', 'parse_error', 'unknown')),
    UNIQUE (id, job_id)
);

ALTER TABLE crawl_jobs ADD CONSTRAINT selected_run_for_job
    FOREIGN KEY (selected_run_id, id) REFERENCES search_runs (id, job_id);

CREATE TABLE providers (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    platform text NOT NULL,
    external_id text NOT NULL,
    UNIQUE (platform, external_id)
);

CREATE TABLE card_snapshots (
    id text PRIMARY KEY,
    platform text NOT NULL,
    url text NOT NULL,
    collected_at timestamptz,
    provider_id bigint REFERENCES providers
);

CREATE TABLE search_results (
    id text PRIMARY KEY,
    job_id bigint NOT NULL REFERENCES crawl_jobs,
    run_id text,
    snapshot_id text REFERENCES card_snapshots,
    legacy_row_id text UNIQUE,
    url text,
    planned_position integer CHECK (planned_position > 0),
    actual_position integer CHECK (actual_position > 0),
    is_ad boolean,
    FOREIGN KEY (run_id, job_id) REFERENCES search_runs (id, job_id),
    UNIQUE (run_id, actual_position),
    UNIQUE (id, run_id)
);

CREATE TABLE organic_top5_slots (
    run_id text NOT NULL REFERENCES search_runs,
    position integer NOT NULL CHECK (position BETWEEN 1 AND 5),
    state text NOT NULL CHECK (state IN ('filled', 'empty', 'unknown')),
    result_id text,
    PRIMARY KEY (run_id, position),
    FOREIGN KEY (result_id, run_id) REFERENCES search_results (id, run_id),
    CHECK ((state = 'filled') = (result_id IS NOT NULL))
);

CREATE TABLE raw_documents (
    id text PRIMARY KEY,
    run_id text REFERENCES search_runs,
    snapshot_id text REFERENCES card_snapshots,
    kind text NOT NULL CHECK (kind IN ('html', 'parser_json', 'api_json')),
    source text NOT NULL,
    body bytea NOT NULL,
    sha256 text NOT NULL,
    CHECK (num_nonnulls(run_id, snapshot_id) = 1)
);

CREATE TABLE media_assets (
    id text PRIMARY KEY,
    run_id text REFERENCES search_runs,
    snapshot_id text REFERENCES card_snapshots,
    kind text NOT NULL CHECK (kind IN ('serp_screenshot', 'card_screenshot', 'photo')),
    source text NOT NULL,
    sha256 text,
    size_bytes bigint CHECK (size_bytes > 0),
    bucket text,
    object_key text,
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'ready')),
    CHECK (num_nonnulls(run_id, snapshot_id) = 1),
    CHECK (status <> 'ready' OR (bucket IS NOT NULL AND object_key IS NOT NULL))
);

CREATE TABLE processing_runs (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    stage text NOT NULL,
    started_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    details jsonb
);

CREATE INDEX crawl_jobs_scenario ON crawl_jobs (scenario_id, platform);
CREATE INDEX search_runs_job ON search_runs (job_id, collected_at);
CREATE INDEX search_results_snapshot ON search_results (snapshot_id);
CREATE INDEX raw_documents_snapshot ON raw_documents (snapshot_id);
CREATE INDEX media_assets_snapshot ON media_assets (snapshot_id);
