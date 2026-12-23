#include <sqlite3.h>
#include "queries.h"
#include <chrono>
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
    Statement insert(db, sql::insert_snapshot);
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
    db.run(sql::initialize);
    for (int i=3; i<argc; ++i) ingest(db,argv[i]);
    fs::path dir(argv[2]);
    fs::create_directories(dir);
    db.run(sql::update_comparisons);
    const auto revision = std::to_string(std::chrono::system_clock::now().time_since_epoch().count());
    const fs::path version = dir / "versions" / revision;
    fs::create_directories(version);
    exportCsv(db, version / "daily.csv", sql::daily_report);
    exportCsv(db, version / "changes.csv", sql::changes_report);
    db.run("COMMIT");
    const fs::path pointer = dir / ("current-" + revision);
    fs::create_directory_symlink(fs::path("versions") / revision, pointer);
    fs::rename(pointer, dir / "current");
    for (const auto* filename : {"daily.csv", "changes.csv"}) {
        const auto alias = dir / (string(filename) + "." + revision);
        fs::create_symlink(fs::path("current") / filename, alias);
        fs::rename(alias, dir / filename);
    }
} catch (const std::exception& e) {
    std::cerr << e.what() << '\n';
    return 1;
}
