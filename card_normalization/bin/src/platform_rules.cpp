#include "platform_rules.hpp"
#include "json_fields.hpp"
#include "marketplace.hpp"
#include "yandex_profile.hpp"

#include <charconv>
#include <cwchar>
#include <iostream>
#include <optional>
#include <sstream>
#include <stdexcept>

namespace fs = std::filesystem;
using std::string;

namespace {
string decode(const string& part) {
    string out;
    for (size_t i = 0; i < part.size(); ++i) {
        if (part[i] == '+') out += ' ';
        else if (part[i] == '%') {
            unsigned value = 0;
            if (i + 2 >= part.size()) throw std::runtime_error("invalid percent escape");
            auto end = part.data() + i + 3;
            auto parsed = std::from_chars(end - 2, end, value, 16);
            if (parsed.ptr != end || parsed.ec != std::errc{}) throw std::runtime_error("invalid percent escape");
            out += static_cast<char>(value);
            i += 2;
        } else out += part[i];
    }
    return out;
}

std::optional<string> query_parameter(string url, const string& key) {
    url = url.substr(0, url.find('#'));
    auto start = url.find('?');
    if (start == string::npos) return {};
    std::istringstream query(url.substr(start + 1));
    string part;
    std::optional<string> result;
    while (std::getline(query, part, '&')) {
        auto eq = part.find('=');
        if (decode(part.substr(0, eq)) != key) continue;
        string value = eq == string::npos ? "" : decode(part.substr(eq + 1));
        if (result && value != *result) throw std::runtime_error("conflicting " + key + " values");
        result = value;
    }
    return result;
}

std::wstring normalized(const string& value, const std::locale& locale) {
    std::mbstate_t state{};
    std::wstring out;
    bool space = false;
    for (size_t i = 0; i < value.size();) {
        wchar_t ch;
        size_t n = std::mbrtowc(&ch, value.data() + i, value.size() - i, &state);
        if (n == static_cast<size_t>(-1) || n == static_cast<size_t>(-2))
            throw std::runtime_error("invalid UTF-8");
        i += n ? n : 1;
        if (std::isspace(ch, locale) || ch == 0xa0 || ch == 0x202f) {
            space = !out.empty();
            continue;
        }
        if (space) out += L' ';
        space = false;
        ch = std::tolower(ch, locale);
        out += ch == L'ё' ? L'е' : ch;
    }
    return out;
}

void add_yandex(json_object* card, const fs::path& html, const string& url) {
    if (!json_object_object_get(card, "html_path")) return;
    auto profile = read_yandex_profile(html, url);
    if (profile.name) put(card, "name", *profile.name);
    if (profile.description) put(card, "description", *profile.description);
    if (profile.service_catalog)
        json_object_object_add(card, "yandex_service_catalog", json_object_get(profile.service_catalog.get()));
}

void add_fields(json_object* card, const MarketplaceFields& fields) {
    for (const auto& [key, value] : fields) put(card, key, value);
}

void add_profi(json_object* card, const fs::path& html, const string& url) {
    auto id = query_parameter(url, "profileId");
    if (!id || id->empty()) throw std::runtime_error("missing ID in card URL");
    put(card, "profile_id", *id);
    if (!json_object_object_get(card, "html_path")) return;

    auto fields = read_profi(html, *id);
    add_fields(card, fields);
    for (auto key : {"name", "description"})
        if (!fields.count(key)) std::cerr << html << ": no unique usable " << key << '\n';
}

void add_avito(json_object* card, const fs::path& html, const string& url) {
    auto id = avito_listing_id(url);
    if (!id) throw std::runtime_error("missing ID in card URL");
    put(card, "listing_id", *id);
    if (!json_object_object_get(card, "html_path")) return;

    auto fields = read_avito(html, *id);
    add_fields(card, fields);
    if (fields.count("listing_unavailability_reason")) {
        std::cerr << html << ": Объявление закрыто. (listing_closed)\n";
        return;
    }
    for (auto key : {"listing_title", "description"})
        if (!fields.count(key)) std::cerr << html << ": no unique usable " << key << '\n';
    if (!fields.count("seller_id")) std::cerr << html << ": no verified seller key\n";
    if (!fields.count("seller_name")) std::cerr << html << ": missing seller name\n";
}

QueryMatch compare_profi_query(json_object* card, const string& url, const string* plan,
                               const std::locale& locale) {
    try {
        auto term = query_parameter(url, "searchTerm");
        if (!term) return QueryMatch::unavailable;
        auto canonical = normalized(*term, locale);
        put(card, "source_search_term", *term);
        if (!plan) return QueryMatch::unavailable;
        bool same = canonical == normalized(*plan, locale);
        json_object_object_add(card, "source_search_term_matches_plan", json_object_new_boolean(same));
        return same ? QueryMatch::match : QueryMatch::mismatch;
    } catch (const std::runtime_error& e) {
        throw std::runtime_error(string("URL searchTerm: ") + e.what());
    }
}
} // namespace

QueryMatch apply_platform_rules(json_object* card, const string& platform, const fs::path& source_path,
                                const string& url, const string* planned_query, const std::locale& locale) {
    auto html = fs::path(source_path).replace_extension(".html");
    try {
        if (platform == "Яндекс Исполнители") add_yandex(card, html, url);
        else if (platform == "Профи.ру") add_profi(card, html, url);
        else if (platform == "Авито Услуги") add_avito(card, html, url);
    } catch (const std::runtime_error& e) {
        std::cerr << html << ": " << e.what() << '\n';
    }
    // A missing profile block does not invalidate the query in the URL.
    if (platform == "Профи.ру") return compare_profi_query(card, url, planned_query, locale);
    return QueryMatch::unavailable;
}

bool uncertain_promotion(const string& platform, const string& label) {
    return label == "Продвинуто" && (platform.empty() || platform == "Авито Услуги");
}
