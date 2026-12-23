#include <sqlite3.h>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>

namespace fs = std::filesystem;
using std::string;

struct Database {
    sqlite3* db = nullptr;
    explicit Database(const char* path) {
        if (sqlite3_open(path, &db) != SQLITE_OK) throw std::runtime_error("Cannot open database");
        sqlite3_busy_timeout(db, 10000);
    }
    ~Database() { sqlite3_close(db); }
    void run(const char* sql) {
        if (sqlite3_exec(db, sql, nullptr, nullptr, nullptr) != SQLITE_OK)
            throw std::runtime_error(sqlite3_errmsg(db));
    }
};

struct Statement {
    sqlite3_stmt* stmt = nullptr;
    sqlite3* db;
    Statement(Database& database, const char* sql) : db(database.db) {
        if (sqlite3_prepare_v2(db, sql, -1, &stmt, nullptr) != SQLITE_OK)
            throw std::runtime_error(sqlite3_errmsg(db));
    }
    ~Statement() { sqlite3_finalize(stmt); }
    int step() {
        int result = sqlite3_step(stmt);
        if (result != SQLITE_DONE && result != SQLITE_ROW) throw std::runtime_error(sqlite3_errmsg(db));
        return result;
    }
};

void ingest(Database& db, const char* path) {
    std::ifstream input(path);
    if (!input) throw std::runtime_error(string("Cannot read ") + path);
    Statement insert(db, R"(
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
    )");
    string line;
    size_t number = 0;
    while (std::getline(input, line)) {
        ++number;
        try {
            if (sqlite3_bind_text(insert.stmt, 1, line.c_str(), -1, SQLITE_TRANSIENT) != SQLITE_OK)
                throw std::runtime_error("Cannot bind input");
            insert.step();
            if (!sqlite3_changes(db.db)) throw std::runtime_error("Invalid key");
            sqlite3_reset(insert.stmt);
        } catch (const std::exception& e) {
            throw std::runtime_error(string(path) + ":" + std::to_string(number) + ": " + e.what());
        }
    }
    if (!input.eof() || number == 0) throw std::runtime_error("Incomplete or empty input");
}

void exportCsv(Database& db, const fs::path& path, const char* sql) {
    Statement query(db, sql);
    std::ofstream out;
    out.exceptions(std::ios::badbit | std::ios::failbit);
    out.open(path);
    bool header = true;
    do {
        for (int i = 0; i < sqlite3_column_count(query.stmt); ++i) {
            if (i) out << ',';
            const char* value = header ? sqlite3_column_name(query.stmt,i) :
                reinterpret_cast<const char*>(sqlite3_column_text(query.stmt,i));
            if (!value) continue;
            out << '"';
            for (; *value; ++value) {
                if (*value == '"') out << '"';
                out << *value;
            }
            out << '"';
        }
        out << '\n';
        header = false;
    } while (query.step() == SQLITE_ROW);
    out.close();
}

int main(int argc, char** argv) try {
    if (argc < 3) throw std::runtime_error("Usage: handler DATABASE OUTPUT_DIR [round.jsonl ...]");
    Database db(argv[1]);
    db.run(R"(BEGIN IMMEDIATE;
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
      END;)");
    for (int i=3; i<argc; ++i) ingest(db,argv[i]);
    fs::path dir(argv[2]);
    fs::create_directories(dir);
    db.run(R"(
      DELETE FROM comparisons WHERE (day,platform,scenario) IN (SELECT * FROM dirty);
      INSERT INTO comparisons
      SELECT n.day,p.day,n.platform,n.scenario,
        (SELECT count(*) FROM (SELECT value FROM json_each(n.ids) INTERSECT SELECT value FROM json_each(p.ids))),
        (SELECT count(*) FROM (SELECT value FROM json_each(n.ids) UNION SELECT value FROM json_each(p.ids)))
      FROM dirty d JOIN snapshots n USING(day,platform,scenario)
      JOIN snapshots p ON p.platform=n.platform AND p.scenario=n.scenario AND p.day=(
        SELECT max(day) FROM snapshots WHERE platform=n.platform AND scenario=n.scenario AND day<n.day)
      WHERE n.status IN ('ok','empty') AND p.status IN ('ok','empty'))");
    exportCsv(db,dir/"daily.csv.tmp",R"(
      SELECT day,platform,attempts,empty,load_errors,parse_errors,1.0*available/attempts availability,
        1.0*positions/nullif(available,0) mean_length,duplicates duplicate_positions
      FROM daily_counts ORDER BY day,platform)");
    exportCsv(db,dir/"changes.csv.tmp",R"(
      SELECT *,1.0*common/nullif(total,0) jaccard FROM comparisons ORDER BY day,platform,scenario)");
    fs::rename(dir/"daily.csv.tmp",dir/"daily.csv");
    fs::rename(dir/"changes.csv.tmp",dir/"changes.csv");
    db.run("COMMIT");
} catch (const std::exception& e) {
    std::cerr << e.what() << '\n';
    return 1;
}
