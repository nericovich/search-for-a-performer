#pragma once

namespace sql {
inline constexpr const char* insert_snapshot = R"(
      INSERT INTO snapshots
      SELECT j->>'date', j->>'platform', j->>'scenario_id', j->>'status',
             CASE WHEN json_type(j,'$.performers')='array'
                   AND NOT EXISTS (SELECT 1 FROM json_each(j,'$.performers')
                                   WHERE type!='text' OR trim(value)='')
                  THEN (SELECT json_group_array(value) FROM json_each(j,'$.performers')) END
      FROM (SELECT json(?1) j)
      WHERE json_type(j,'$.date')='text' AND json_type(j,'$.platform')='text'
        AND json_type(j,'$.scenario_id')='text'
      ON CONFLICT(day,platform,scenario) DO UPDATE SET
        ids=CASE WHEN ids=excluded.ids AND status=excluded.status THEN ids END
    )";

inline constexpr const char* initialize = R"(BEGIN IMMEDIATE;
      CREATE TABLE IF NOT EXISTS snapshots(
        day TEXT NOT NULL CHECK(day GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]' AND date(day,'+0 days') IS day),
        platform TEXT NOT NULL CHECK(length(trim(platform))>0),
        scenario TEXT NOT NULL CHECK(length(trim(scenario))>0),
        status TEXT NOT NULL CHECK(status IN ('ok','empty','load_error','parse_error')),
        ids TEXT NOT NULL CHECK((json_array_length(ids)>0)=(status='ok')),
        PRIMARY KEY(day,platform,scenario)) WITHOUT ROWID;
      CREATE INDEX IF NOT EXISTS timeline ON snapshots(platform,scenario,day);
      CREATE TABLE IF NOT EXISTS daily_counts(day,platform,attempts,empty,load_errors,parse_errors,
        available,positions,duplicates,PRIMARY KEY(day,platform)) WITHOUT ROWID;
      CREATE TABLE IF NOT EXISTS comparisons(day,previous_day,platform,scenario,common,total,
        PRIMARY KEY(day,platform,scenario)) WITHOUT ROWID;
      CREATE TEMP TABLE dirty(day,platform,scenario,PRIMARY KEY(day,platform,scenario)) WITHOUT ROWID;
      CREATE TEMP TRIGGER added AFTER INSERT ON snapshots BEGIN
        INSERT INTO daily_counts VALUES(new.day,new.platform,1,new.status='empty',new.status='load_error',
          new.status='parse_error',new.status IN ('ok','empty'),json_array_length(new.ids),
          json_array_length(new.ids)-(SELECT count(DISTINCT value) FROM json_each(new.ids)))
        ON CONFLICT(day,platform) DO UPDATE SET attempts=attempts+1,empty=empty+excluded.empty,
          load_errors=load_errors+excluded.load_errors,parse_errors=parse_errors+excluded.parse_errors,
          available=available+excluded.available,positions=positions+excluded.positions,
          duplicates=duplicates+excluded.duplicates;
        INSERT OR IGNORE INTO dirty VALUES(new.day,new.platform,new.scenario);
        INSERT OR IGNORE INTO dirty SELECT day,platform,scenario FROM snapshots
          WHERE platform=new.platform AND scenario=new.scenario AND day>new.day ORDER BY day LIMIT 1;
      END;)";

inline constexpr const char* update_comparisons = R"(
      DELETE FROM comparisons WHERE (day,platform,scenario) IN (SELECT * FROM dirty);
      INSERT INTO comparisons
      SELECT n.day,p.day,n.platform,n.scenario,
        (SELECT count(*) FROM (SELECT value FROM json_each(n.ids) INTERSECT SELECT value FROM json_each(p.ids))),
        (SELECT count(*) FROM (SELECT value FROM json_each(n.ids) UNION SELECT value FROM json_each(p.ids)))
      FROM dirty d JOIN snapshots n USING(day,platform,scenario)
      JOIN snapshots p ON p.platform=n.platform AND p.scenario=n.scenario AND p.day=(
        SELECT max(day) FROM snapshots WHERE platform=n.platform AND scenario=n.scenario AND day<n.day)
      WHERE n.status IN ('ok','empty') AND p.status IN ('ok','empty'))";

inline constexpr const char* daily_report = R"(
      SELECT day,platform,attempts,empty,load_errors,parse_errors,1.0*available/attempts availability,
        1.0*positions/nullif(available,0) mean_length,duplicates duplicate_positions
      FROM daily_counts ORDER BY day,platform)";

inline constexpr const char* changes_report = R"(
      SELECT *,1.0*common/nullif(total,0) jaccard FROM comparisons ORDER BY day,platform,scenario)";

} // namespace sql
