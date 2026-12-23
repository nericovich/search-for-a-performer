CREATE TABLE observation (
    scenario TEXT NOT NULL, slice TEXT NOT NULL, platform TEXT NOT NULL,
    status TEXT NOT NULL, date TEXT, ads INTEGER NOT NULL,
    query_mismatch INTEGER NOT NULL CHECK (query_mismatch IN (0, 1)),
    city TEXT, search_filters TEXT,
    PRIMARY KEY (scenario, slice, platform)
) STRICT;

CREATE TABLE slot (
    scenario TEXT NOT NULL, slice TEXT NOT NULL, platform TEXT NOT NULL,
    rank INTEGER NOT NULL CHECK (rank BETWEEN 1 AND 5),
    state TEXT NOT NULL CHECK (state IN ('filled', 'empty', 'unknown')),
    verdict TEXT CHECK (verdict IN ('exact', 'possible', 'other')),
    explicitly_unknown INTEGER NOT NULL,
    provider TEXT,
    PRIMARY KEY (scenario, slice, platform, rank),
    FOREIGN KEY (scenario, slice, platform) REFERENCES observation
) STRICT;

CREATE VIEW observation_metrics AS
WITH slot_counts AS (
    SELECT scenario, slice, platform,
           SUM(state = 'filled') AS filled,
           SUM(state = 'unknown') AS unknown_slots,
           SUM(state = 'filled' AND verdict IS NULL) AS unlabelled,
           SUM(explicitly_unknown) AS unknown_labels,
           SUM(verdict IS 'exact') AS exact,
           SUM(verdict IN ('exact', 'possible') IS TRUE) AS upper,
           COUNT(DISTINCT provider) AS unique_providers,
           COUNT(provider) AS identified
    FROM slot GROUP BY scenario, slice, platform
)
SELECT observation.*,
       filled, unknown_slots, unlabelled, unknown_labels, exact, upper,
       identified, unique_providers,
       status IN ('ok', 'empty') AS available,
       status IN ('ok', 'empty') AND unknown_slots = 0 AS confirmed,
       status IN ('ok', 'empty') AND unknown_slots = 0 AND unlabelled = 0 AND query_mismatch = 0 AS scored
FROM observation JOIN slot_counts USING (scenario, slice, platform);

CREATE VIEW provider_overlap AS
WITH sets AS (
    SELECT DISTINCT scenario, platform, slice, provider FROM slot WHERE provider IS NOT NULL
)
SELECT a.scenario, a.platform, a.slice AS first, b.slice AS second,
       a.unique_providers + b.unique_providers - (
         SELECT COUNT(*) FROM sets AS x JOIN sets AS y USING (scenario, platform, provider)
         WHERE x.scenario = a.scenario AND x.platform = a.platform
           AND x.slice = a.slice AND y.slice = b.slice
       ) AS union_size,
       (SELECT COUNT(*) FROM sets AS x JOIN sets AS y USING (scenario, platform, provider)
        WHERE x.scenario = a.scenario AND x.platform = a.platform
          AND x.slice = a.slice AND y.slice = b.slice
       ) AS intersection_size
FROM observation_metrics AS a JOIN observation_metrics AS b USING (scenario, platform)
WHERE a.slice < b.slice AND a.confirmed AND b.confirmed
  AND a.identified = a.filled AND b.identified = b.filled;
