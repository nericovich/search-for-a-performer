ALTER TABLE media_assets
    ADD COLUMN IF NOT EXISTS content_type text,
    ADD COLUMN IF NOT EXISTS uploaded_by text,
    ADD COLUMN IF NOT EXISTS uploaded_at timestamptz;
