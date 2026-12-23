ALTER TABLE search_runs
    ADD COLUMN IF NOT EXISTS city text,
    ADD COLUMN IF NOT EXISTS submitted_by text,
    ADD COLUMN IF NOT EXISTS ingest_digest text;
