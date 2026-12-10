#include "search_observations.hpp"
#include <algorithm>
#include <climits>
#include <fstream>
#include <iostream>
#include <set>
#include <stdexcept>

namespace {
using std::string;
using Obj = std::shared_ptr<json_object>;
Obj own(json_object *p) { return Obj(p, json_object_put); }
auto get(json_object *o, const char *k) { return json_object_object_get(o, k); }
void copy(json_object *dest, const char *key, json_object *value) {
    json_object_object_add(dest, key, json_object_get(value));
}
void put(json_object *dest, const char *key, const string &value) {
    json_object_object_add(dest, key,
                           json_object_new_string_len(value.data(), static_cast<int>(value.size())));
}
json_object *checked(json_object *o, const char *k, json_type type, bool required = false) {
    auto v = get(o, k);
    if ((!v && required) || (v && !json_object_is_type(v, type)))
        throw std::runtime_error(string("invalid ") + k);
    return v;
}
string str(json_object *o, const char *k, bool required = false) {
    auto v = checked(o, k, json_type_string, required);
    string s = v ? string(json_object_get_string(v), static_cast<size_t>(json_object_get_string_len(v))) : "";
    if (required && s.empty())
        throw std::runtime_error(string("empty ") + k);
    return s;
}
Obj parse(const string &line) {
    if (line.size() >= INT_MAX)
        throw std::runtime_error("oversized log entry");
    std::unique_ptr<json_tokener, decltype(&json_tokener_free)> t(json_tokener_new(), json_tokener_free);
    if (!t)
        throw std::bad_alloc();
    json_tokener_set_flags(t.get(), JSON_TOKENER_STRICT | JSON_TOKENER_VALIDATE_UTF8);
    auto o = own(json_tokener_parse_ex(t.get(), line.c_str(), static_cast<int>(line.size()) + 1));
    if (!json_object_is_type(o.get(), json_type_object) ||
        json_tokener_get_error(t.get()) != json_tokener_success ||
        json_tokener_get_parse_end(t.get()) != line.size())
        throw std::runtime_error("invalid JSON object");
    return o;
}

// Keep positions with unknown ad status in the sequence: they break the certified prefix.
void rank(json_object *observation, std::vector<Obj> &shows, bool ended) {
    auto position = [](const Obj &o) { return json_object_get_int64(get(o.get(), "position_in_results")); };
    std::stable_sort(shows.begin(), shows.end(), [&](const Obj &a, const Obj &b) {
        auto x = position(a), y = position(b);
        return x && (!y || x < y);
    });
    auto all = json_object_new_array(), ads = json_object_new_array(), slots = json_object_new_array();
    json_object_object_add(observation, "impressions", all);
    json_object_object_add(observation, "ads", ads);
    json_object_object_add(observation, "organic_top5", slots);
    int64_t previous = 0;
    bool prefix = true;
    for (auto &show : shows) {
        auto o = show.get();
        auto p = position(show);
        if (p && p == previous)
            throw std::runtime_error("duplicate position_in_results");
        auto ad = get(o, "is_ad");
        if (!p || p - 1 != previous || !ad)
            prefix = false;
        previous = p;
        json_object_array_add(all, json_object_get(o));
        copy(o, "organic_position", nullptr);
        if (ad && json_object_get_boolean(ad))
            json_object_array_add(ads, json_object_get(o));
        else if (prefix && json_object_array_length(slots) < 5) {
            int number = static_cast<int>(json_object_array_length(slots)) + 1;
            json_object_object_add(o, "organic_position", json_object_new_int(number));
            auto slot = json_object_new_object();
            put(slot, "state", "filled");
            copy(slot, "position_in_results", get(o, "position_in_results"));
            json_object_array_add(slots, slot);
        }
    }
    bool complete = json_object_array_length(slots) == 5 || (ended && prefix);
    while (json_object_array_length(slots) < 5) {
        auto slot = json_object_new_object();
        put(slot, "state", complete ? "empty" : "unknown");
        json_object_array_add(slots, slot);
    }
    put(observation, "top5_state", complete ? "confirmed" : shows.empty() ? "unverified" : "partial");
}
} // namespace

void SearchObservations::load(const std::filesystem::path &input, const std::filesystem::path &archive,
                              const MetadataTable &scenarios) {
    input_ = input;
    std::ifstream in(input);
    if (!in)
        throw std::runtime_error("cannot open " + input.string());
    std::set<string> ids;
    size_t number = 0;
    string line;
    while (std::getline(in, line)) {
        ++number;
        try {
            auto data = parse(line);
            auto src = data.get();
            auto record = own(json_object_new_object());
            auto o = record.get();
            auto id = str(src, "collection_id", true);
            auto status = str(src, "status", true);
            if (!ids.insert(id).second)
                throw std::runtime_error("duplicate collection_id: " + id);
            if (status != "ok" && status != "empty" && status != "load_error" && status != "parse_error" &&
                status != "unknown")
                throw std::runtime_error("unknown status: " + status);
            for (auto k : {"collection_id", "status", "scenario_id", "platform", "slice", "collected_at",
                           "city", "entered_query", "displayed_query", "serp_url", "screenshot_path"})
                copy(o, k, checked(src, k, json_type_string));
            auto screenshot = str(src, "screenshot_path");
            if (!screenshot.empty()) {
                std::filesystem::path p(screenshot);
                if (p.is_absolute() || std::find(p.begin(), p.end(), "..") != p.end() ||
                    !std::filesystem::is_regular_file(archive / p))
                    throw std::runtime_error("invalid screenshot: " + screenshot);
            }
            copy(o, "filters", checked(src, "filters", json_type_object));
            auto sc = scenarios.find(str(src, "scenario_id"));
            if (sc != scenarios.end())
                put(o, "planned_query", sc->second.at("planned_query"));
            else
                copy(o, "planned_query", nullptr);
            auto end = checked(src, "end_of_results", json_type_boolean);
            copy(o, "end_of_results", end);
            auto arr = checked(src, "impressions", json_type_array, true);
            if (status == "load_error" && json_object_array_length(arr) != 0)
                throw std::runtime_error("load_error requires an empty impressions array");
            std::vector<Obj> shows;
            for (size_t i = 0; i < json_object_array_length(arr); ++i) {
                auto raw = json_object_array_get_idx(arr, i);
                if (!json_object_is_type(raw, json_type_object))
                    throw std::runtime_error("invalid impression");
                auto show = own(json_object_new_object());
                auto s = show.get();
                for (auto k : {"row_id", "display_name", "ad_label"})
                    copy(s, k, checked(raw, k, json_type_string));
                auto pos = checked(raw, "position_in_results", json_type_int);
                if (pos && json_object_get_int64(pos) < 1)
                    throw std::runtime_error("position must be positive");
                copy(s, "position_in_results", pos);
                auto ad = checked(raw, "is_ad", json_type_boolean);
                if (str(raw, "ad_label") == "Продвинуто" &&
                    (!get(src, "platform") || str(src, "platform") == "Авито Услуги"))
                    ad = nullptr;
                copy(s, "is_ad", ad);
                shows.push_back(show);
            }
            if (status == "empty" && (!shows.empty() || (end && !json_object_get_boolean(end))))
                throw std::runtime_error("contradictory empty observation");
            const bool ended =
                status == "empty" || (status == "ok" && !shows.empty() && json_object_get_boolean(end));
            rank(o, shows, ended);
            for (auto &show : shows) {
                auto row = str(show.get(), "row_id");
                if (row.empty())
                    continue;
                auto link = own(json_object_new_object());
                put(link.get(), "collection_id", id);
                for (auto k : {"position_in_results", "is_ad", "organic_position"})
                    copy(link.get(), k, get(show.get(), k));
                by_card_[row].push_back(link);
            }
            records_.push_back(record);
        } catch (const std::runtime_error &e) {
            throw std::runtime_error(input.string() + ":" + std::to_string(number) + ": " + e.what());
        }
    }
    if (in.bad())
        throw std::runtime_error("read error: " + input.string());
}

// Resolve foreign keys against the same accepted IDs that produced cards.jsonl.
void SearchObservations::write(std::ostream &output, const std::set<string> &accepted_ids,
                               const MetadataTable &markup) const {
    size_t line = 0;
    for (const auto &record : records_) {
        ++line;
        auto o = record.get();
        auto shows = get(o, "impressions");
        auto slots = get(o, "organic_top5");
        for (size_t i = 0; i < json_object_array_length(shows); ++i) {
            auto show = json_object_array_get_idx(shows, i);
            auto id = str(show, "row_id");
            if (get(show, "row_id") && !accepted_ids.count(id)) {
                std::cerr << input_.string() << ":" << line << ": " << str(o, "collection_id")
                          << ": no accepted card for row_id '" << id << "'\n";
                copy(show, "row_id", nullptr); // ads and impressions share the same object
            } else if (auto plan = markup.find(id); plan != markup.end()) {
                for (auto k : {"scenario_id", "platform", "slice"})
                    if (get(o, k) && plan->second.at(k) != str(o, k))
                        throw std::runtime_error(input_.string() + ":" + std::to_string(line) +
                                                 ": plan conflict for " + id + " in " + k);
            }
            int rank = json_object_get_int(get(show, "organic_position"));
            if (rank) {
                auto slot = json_object_array_get_idx(slots, static_cast<size_t>(rank - 1));
                copy(slot, "row_id", get(show, "row_id"));
            }
        }
        output << json_object_to_json_string_ext(o, JSON_C_TO_STRING_PLAIN) << '\n';
    }
}

void SearchObservations::attach(json_object *card, const string &row_id) const {
    auto links = json_object_new_array();
    json_object_object_add(card, "search_impressions", links);
    auto it = by_card_.find(row_id);
    if (it == by_card_.end())
        return;
    for (auto &link : it->second)
        json_object_array_add(links, json_object_get(link.get()));
    if (it->second.size() == 1) {
        auto link = it->second.front().get();
        for (auto k : {"position_in_results", "is_ad"})
            copy(card, k, get(link, k));
    }
}
