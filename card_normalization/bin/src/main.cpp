#include "search_observations.hpp"
#include "platform_rules.hpp"
#include "json_fields.hpp"
#include "report_publication.hpp"
#include <json-c/json.h>
#include <algorithm>
#include <charconv>
#include <climits>
#include <clocale>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <locale>
#include <map>
#include <memory>
#include <set>
#include <sstream>
#include <stdexcept>
#include <string>
#include <tuple>
#include <vector>

namespace fs = std::filesystem;
using std::string;
using Record = std::map<string, string>;
using Table = std::map<string, Record>;
using Json = std::unique_ptr<json_object, decltype(&json_object_put)>;

static int errors = 0;
void report(const string& id, const string& reason) {
    std::cerr << id << ": " << reason << '\n';
    ++errors;
}

// Read one CSV record, including quoted commas, doubled quotes and embedded LF.
bool csv_record(std::istream& input, std::vector<string>& fields) {
    fields.clear();
    if (input.peek() == EOF) return false;
    string field;
    bool quoted = false;
    char c;
    while (input.get(c)) {
        if (quoted) {
            if (c != '"') field += c;
            else if (input.peek() == '"') { input.get(); field += '"'; }
            else quoted = false;
        } else if (c == '"' && field.empty()) quoted = true;
        else if (c == ',') { fields.push_back(field); field.clear(); }
        else if (c == '\n' || c == '\r') {
            if (c == '\r' && input.peek() == '\n') input.get();
            break;
        } else field += c;
    }
    if (quoted) throw std::runtime_error("unterminated quoted CSV field");
    fields.push_back(field);
    return true;
}

Table read_table(const fs::path& path, const std::vector<string>& columns) {
    std::ifstream input(path, std::ios::binary);
    std::vector<string> header, fields;
    if (!csv_record(input, header)) throw std::runtime_error("missing CSV: " + path.string());
    std::vector<size_t> indices;
    for (auto& name : columns) {
        if (std::count(header.begin(), header.end(), name) != 1)
            throw std::runtime_error(path.string() + ": missing or ambiguous " + name);
        const auto column = std::find(header.begin(), header.end(), name);
        indices.push_back(static_cast<size_t>(column - header.begin()));
    }
    Table table;
    std::set<string> ambiguous;
    size_t number = 1;
    while (csv_record(input, fields)) {
        ++number;
        if (fields.size() != header.size() || fields[indices.front()].empty()) {
            report(path.string() + " record " + std::to_string(number), "invalid width or empty key");
            continue;
        }
        Record row;
        for (size_t i = 0; i < columns.size(); ++i) row[columns[i]] = fields[indices[i]];
        const string key = row.at(columns.front());
        if (!table.emplace(key, row).second) {
            report(path.string() + " " + key, "duplicate key");
            ambiguous.insert(key);
        }
    }
    for (auto& key : ambiguous) table.erase(key);
    return table;
}

Json read_card(const fs::path& path) {
    std::ifstream input(path, std::ios::binary);
    if (!input) throw std::runtime_error("cannot open");
    std::ostringstream buffer;
    buffer << input.rdbuf();
    string data = buffer.str();
    if (data.size() >= INT_MAX) throw std::runtime_error("JSON exceeds parser limit");
    std::unique_ptr<json_tokener, decltype(&json_tokener_free)> tok(json_tokener_new(), json_tokener_free);
    if (!tok) throw std::bad_alloc();
    json_tokener_set_flags(tok.get(), JSON_TOKENER_STRICT | JSON_TOKENER_VALIDATE_UTF8);
    Json obj(json_tokener_parse_ex(tok.get(), data.c_str(), static_cast<int>(data.size()) + 1), json_object_put);
    if (json_tokener_get_error(tok.get()) != json_tokener_success ||
        json_tokener_get_parse_end(tok.get()) != data.size() || !json_object_is_type(obj.get(), json_type_object))
        throw std::runtime_error(string("expected JSON object: ") + json_tokener_error_desc(json_tokener_get_error(tok.get())));
    return obj;
}

void write_line(std::ostream& out, json_object* obj) {
    out << json_object_to_json_string_ext(obj, JSON_C_TO_STRING_PLAIN) << '\n';
}
std::ofstream output_file(const fs::path& path) {
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (!out) throw std::runtime_error("cannot write " + path.string());
    out.exceptions(std::ios::badbit | std::ios::failbit);
    return out;
}

void initialize_card_fields(json_object* obj) {
    for (auto key : {"scenario_id", "slice", "platform", "planned_position", "planned_query", "query_type",
                     "target", "condition", "name", "description", "yandex_service_catalog", "profile_id",
                     "listing_id", "listing_title", "listing_unavailability_reason", "seller_id", "seller_name",
                     "position_in_results", "is_ad", "source_search_term", "source_search_term_matches_plan"})
        null_field(obj, key);
}

int run(const fs::path& root, const fs::path& metadata, const fs::path& output, const char* journal,
        bool optional_png, bool api_capture) {
    const auto markup = read_table(metadata / "markup.csv", {"row_id","scenario_id","slice","platform","planned_position"});
    const auto scenarios = read_table(metadata / "scenarios.csv", {"scenario_id","planned_query","query_type","target","condition"});
    const char* selected = std::setlocale(LC_CTYPE, "C.UTF-8");
    if (!selected) selected = std::setlocale(LC_CTYPE, "ru_RU.UTF-8");
    if (!selected) throw std::runtime_error("requires C.UTF-8 or ru_RU.UTF-8 locale");
    const std::locale locale(selected);
    std::vector<fs::path> files;
    for (auto& entry : fs::directory_iterator(root / "cards"))
        if (entry.is_regular_file() && entry.path().extension() == ".json") files.push_back(entry.path());
    std::sort(files.begin(), files.end());
    fs::create_directories(output);
    reports::Publication publication(output);
    auto cards = output_file(publication.staged(reports::names[0]));
    auto absent = output_file(publication.staged(reports::names[1]));
    auto searches = output_file(publication.staged(reports::names[2]));
    SearchObservations observations;
    if (journal) observations.load(journal, root, scenarios);
    std::set<string> stems, observed_ids, accepted_ids;
    std::set<std::tuple<string,string,string>> groups;
    int written = 0, matched = 0, missing = 0, mismatches = 0;
    for (const auto& path : files) {
        stems.insert(path.stem().string());
        Json src(nullptr, json_object_put);
        try { src = read_card(path); }
        catch (const std::runtime_error& e) { report(path.string(), e.what()); continue; }
        Record source;
        bool valid = true;
        for (auto key : {"row_id","url","collected_at","extracted_text"}) {
            json_object* field = nullptr;
            if (!json_object_object_get_ex(src.get(), key, &field) || !json_object_is_type(field, json_type_string)) {
                report(path.string(), string("missing or non-string ") + key);
                valid = false;
            } else {
                const auto length = static_cast<size_t>(json_object_get_string_len(field));
                source[key] = string(json_object_get_string(field), length);
                if (source[key].find_first_not_of(" \t\r\n") == string::npos) {
                    report(path.string(), string("empty ") + key);
                    valid = false;
                }
            }
        }
        const string& id = source["row_id"];
        const bool repeated = !id.empty() && !observed_ids.insert(id).second;
        if (id != path.stem().string()) {
            report(path.string(), string(repeated ? "duplicate row_id differs from filename: " :
                                                  "row_id differs from filename: ") + id);
            valid = false;
        }
        if (!valid) continue;
        if (!accepted_ids.insert(id).second) {
            report(path.string(), "duplicate card row_id: " + id);
            continue;
        }
        Json record(json_object_new_object(), json_object_put);
        auto* obj = record.get();
        for (auto key : {"row_id","url","collected_at","extracted_text"}) put(obj, key, source.at(key));
        for (auto ext : {"json","html","png"}) {
            auto sibling = fs::path(path).replace_extension(ext);
            string key = string(ext) + "_path";
            if (fs::is_regular_file(sibling)) put(obj, key, sibling.lexically_relative(root).generic_string());
            else {
                null_field(obj, key);
                if (!(optional_png && key == "png_path"))
                    report(path.string(), "missing " + sibling.filename().string());
            }
        }
        initialize_card_fields(obj);
        auto plan = markup.find(id);
        if (plan == markup.end()) report(path.string(), "no unique markup row for " + id);
        else {
            const auto& row = plan->second;
            for (auto key : {"scenario_id","slice","platform"}) put(obj, key, row.at(key));
            auto& pos = row.at("planned_position");
            int position = 0;
            auto number = std::from_chars(pos.data(), pos.data()+pos.size(), position);
            if (number.ec == std::errc{} && number.ptr == pos.data()+pos.size() && position > 0)
                json_object_object_add(obj, "planned_position", json_object_new_int(position));
            else if (!api_capture || !pos.empty()) report(id, "invalid planned_position: " + pos);
            auto scenario = scenarios.find(row.at("scenario_id"));
            if (scenario == scenarios.end()) report(id, "no unique scenario " + row.at("scenario_id"));
            else {
                for (auto key : {"planned_query","query_type","target","condition"}) put(obj, key, scenario->second.at(key));
                ++matched;
                groups.emplace(row.at("scenario_id"), row.at("slice"), row.at("platform"));
            }
            const string* query = scenario == scenarios.end() ? nullptr : &scenario->second.at("planned_query");
            try {
                auto match = apply_platform_rules(obj, row.at("platform"), path, source.at("url"), query, locale);
                if (match == QueryMatch::mismatch) ++mismatches;
            } catch (const std::runtime_error& e) {
                report(id, e.what());
            }
        }
        observations.attach(obj, id);
        write_line(cards, obj);
        ++written;
    }
    for (const auto& [id, row] : markup) {
        if (row.at("slice") != "Первый" || accepted_ids.count(id)) continue;
        Json obj(json_object_new_object(), json_object_put);
        for (auto& [key, value] : row) put(obj.get(), key, value);
        const bool has_candidate = stems.count(id) || observed_ids.count(id);
        put(obj.get(), "reason", has_candidate ? "card_rejected" : "file_absent");
        write_line(absent, obj.get());
        ++missing;
    }
    observations.write(searches, accepted_ids, markup);
    searches.close();
    cards.close();
    absent.close();
    publication.publish();
    std::cout << "files=" << files.size() << " written=" << written << " groups=" << groups.size()
              << " matched_both=" << matched << " missing_first_slice=" << missing
              << " query_mismatches=" << mismatches << " errors=" << errors << '\n';
    return errors ? 1 : 0;
}

int main(int argc, char** argv) {
    const string mode = argc == 6 ? argv[5] : "";
    const bool api_capture = mode == "--api-capture";
    const bool optional_png = api_capture || mode == "--optional-png";
    if (argc != 4 && argc != 5 && !optional_png) {
        std::cerr << "Usage: normalize_cards ARCHIVE_DIR METADATA_DIR OUTPUT_DIR "
                     "[SEARCH_LOG.jsonl [--optional-png|--api-capture]]\n";
        return 2;
    }
    try { return run(argv[1], argv[2], argv[3], argv[4], optional_png, api_capture); }
    catch (const std::exception& e) { std::cerr << e.what() << '\n'; return 2; }
}
