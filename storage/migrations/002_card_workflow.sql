CREATE TABLE IF NOT EXISTS api_tokens (
    id uuid PRIMARY KEY,
    subject text NOT NULL,
    role text NOT NULL CHECK (role IN ('reader', 'editor', 'publisher')),
    token_digest text NOT NULL UNIQUE,
    created_at timestamptz NOT NULL DEFAULT now(),
    revoked_at timestamptz
);

CREATE TABLE IF NOT EXISTS card_revisions (
    id uuid PRIMARY KEY,
    result_id text NOT NULL REFERENCES search_results,
    base_id uuid,
    data jsonb NOT NULL CHECK (jsonb_typeof(data) = 'object'),
    created_by text NOT NULL,
    updated_by text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    edit_version integer NOT NULL DEFAULT 1 CHECK (edit_version > 0),
    published_at timestamptz,
    published_by text,
    publication_version integer CHECK (publication_version > 0),
    UNIQUE (id, result_id),
    UNIQUE (result_id, publication_version),
    FOREIGN KEY (base_id, result_id) REFERENCES card_revisions (id, result_id),
    CHECK (num_nonnulls(published_at, published_by, publication_version) IN (0, 3))
);

CREATE INDEX IF NOT EXISTS card_revisions_published
    ON card_revisions (result_id, publication_version DESC) WHERE publication_version IS NOT NULL;

CREATE INDEX IF NOT EXISTS card_revisions_history
    ON card_revisions (result_id, created_at DESC, id);
