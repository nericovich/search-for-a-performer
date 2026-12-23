CREATE TABLE IF NOT EXISTS capture_normalizations (
    run_id text NOT NULL REFERENCES search_runs (id),
    version text NOT NULL,
    payload jsonb NOT NULL CHECK (jsonb_typeof(payload) IN ('object', 'array')),
    created_by text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, version)
);
