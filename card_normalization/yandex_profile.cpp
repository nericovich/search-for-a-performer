#include "yandex_profile.hpp"

#include <json-c/json.h>
#include <libxml/HTMLparser.h>
#include <libxml/xpath.h>

#include <climits>
#include <iostream>
#include <memory>
#include <vector>

namespace {
struct FreeXmlString {
    void operator()(xmlChar* p) const { xmlFree(p); }
};
using XmlString = std::unique_ptr<xmlChar, FreeXmlString>;

bool is_business_type(json_object* type) {
    if (json_object_is_type(type, json_type_array)) {
        for (size_t i = 0; i < json_object_array_length(type); ++i)
            if (is_business_type(json_object_array_get_idx(type, i))) return true;
        return false;
    }
    if (!json_object_is_type(type, json_type_string)) return false;
    std::string value(json_object_get_string(type), static_cast<size_t>(json_object_get_string_len(type)));
    return value == "LocalBusiness" || value == "https://schema.org/LocalBusiness" ||
           value == "http://schema.org/LocalBusiness";
}

std::optional<std::string> text_field(json_object* node, const char* key) {
    auto* value = json_object_object_get(node, key);
    if (!json_object_is_type(value, json_type_string)) return {};
    std::string text(json_object_get_string(value), static_cast<size_t>(json_object_get_string_len(value)));
    if (text.find_first_not_of(" \r\t\n") == std::string::npos) return {};
    return text;
}

void collect_businesses(json_object* node, std::vector<YandexProfile>& profiles) {
    if (json_object_is_type(node, json_type_array)) {
        for (size_t i = 0; i < json_object_array_length(node); ++i)
            collect_businesses(json_object_array_get_idx(node, i), profiles);
    } else if (json_object_is_type(node, json_type_object)) {
        if (is_business_type(json_object_object_get(node, "@type")))
            profiles.push_back({text_field(node, "name"), text_field(node, "description")});
        collect_businesses(json_object_object_get(node, "@graph"), profiles);
    }
}
} // namespace

YandexProfile read_yandex_profile(const std::filesystem::path& html, const std::string& source_url) {
    auto warn = [&](const std::string& message) { std::cerr << html.string() << ": " << message << '\n'; };
    std::unique_ptr<xmlDoc, decltype(&xmlFreeDoc)> doc(
        htmlReadFile(html.c_str(), "UTF-8", HTML_PARSE_NONET | HTML_PARSE_NOERROR | HTML_PARSE_NOWARNING),
        xmlFreeDoc);
    if (!doc) { warn("cannot parse HTML"); return {}; }

    std::unique_ptr<xmlXPathContext, decltype(&xmlXPathFreeContext)> ctx(
        xmlXPathNewContext(doc.get()), xmlXPathFreeContext);
    const auto* query = BAD_CAST
        "//script[normalize-space(@type)='application/ld+json'] | "
        "//link[contains(concat(' ', normalize-space(translate(@rel,'ABCDEFGHIJKLMNOPQRSTUVWXYZ',"
        "'abcdefghijklmnopqrstuvwxyz')), ' '), ' canonical ')]";
    std::unique_ptr<xmlXPathObject, decltype(&xmlXPathFreeObject)> nodes(
        ctx ? xmlXPathEvalExpression(query, ctx.get()) : nullptr, xmlXPathFreeObject);
    if (!nodes || !nodes->nodesetval) { warn("cannot inspect HTML metadata"); return {}; }

    std::vector<YandexProfile> profiles;
    bool has_canonical = false;
    for (int i = 0; i < nodes->nodesetval->nodeNr; ++i) {
        auto* node = nodes->nodesetval->nodeTab[i];
        if (xmlStrEqual(node->name, BAD_CAST "link")) {
            XmlString href(xmlGetProp(node, BAD_CAST "href"));
            if (href && *href) {
                has_canonical = true;
                std::string canonical(reinterpret_cast<const char*>(href.get()));
                if (canonical != source_url) {
                    warn("canonical URL mismatch: HTML=" + canonical + " JSON=" + source_url);
                    return {};
                }
            }
            continue;
        }
        XmlString content(xmlNodeGetContent(node));
        if (!content) continue;
        const int length = xmlStrlen(content.get());
        if (length == INT_MAX) { warn("oversized JSON-LD"); continue; }
        std::unique_ptr<json_tokener, decltype(&json_tokener_free)> tok(json_tokener_new(), json_tokener_free);
        if (!tok) throw std::bad_alloc();
        json_tokener_set_flags(tok.get(), JSON_TOKENER_STRICT | JSON_TOKENER_VALIDATE_UTF8);
        std::unique_ptr<json_object, decltype(&json_object_put)> root(
            json_tokener_parse_ex(tok.get(), reinterpret_cast<const char*>(content.get()), length + 1),
            json_object_put);
        if (json_tokener_get_error(tok.get()) != json_tokener_success) { warn("invalid JSON-LD"); continue; }
        collect_businesses(root.get(), profiles);
    }
    if (!has_canonical) warn("missing canonical URL");
    if (profiles.size() != 1) {
        warn("expected one LocalBusiness, found " + std::to_string(profiles.size()));
        return {};
    }
    if (!profiles.front().name) warn("LocalBusiness has no usable name");
    if (!profiles.front().description) warn("LocalBusiness has no usable description");
    return profiles.front();
}
