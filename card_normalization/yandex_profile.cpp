#include "yandex_profile.hpp"

#include <json-c/json.h>
#include <libxml/HTMLparser.h>
#include <libxml/xpath.h>
#include <libxml/uri.h>
#include <stdexcept>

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
            profiles.push_back({text_field(node, "name"), text_field(node, "description"), {}});
        collect_businesses(json_object_object_get(node, "@graph"), profiles);
    }
}
using Json = std::shared_ptr<json_object>;

Json parse_script(xmlNode* node) {
    XmlString content(xmlNodeGetContent(node));
    if (!content) return {};
    const int length = xmlStrlen(content.get());
    if (length == INT_MAX) return {};
    std::unique_ptr<json_tokener, decltype(&json_tokener_free)> tok(json_tokener_new(), json_tokener_free);
    if (!tok) throw std::bad_alloc();
    json_tokener_set_flags(tok.get(), JSON_TOKENER_STRICT | JSON_TOKENER_VALIDATE_UTF8);
    Json root(json_tokener_parse_ex(tok.get(), reinterpret_cast<const char*>(content.get()), length + 1),
              json_object_put);
    if (json_tokener_get_error(tok.get()) != json_tokener_success) return {};
    return root;
}

// Copy each departure flag only to its own node. Unknown and explicit false differ.
Json catalog_node(json_object* node) {
    if (!text_field(node, "name")) throw std::runtime_error("missing catalog node name");
    Json result(json_object_new_object(), json_object_put);
    json_object_object_add(result.get(), "name", json_object_get(json_object_object_get(node, "name")));
    auto* attrs = json_object_object_get(node, "attrs");
    auto* flag = json_object_object_get(attrs, "isAbleToDeparture");
    json_object_object_add(result.get(), "is_able_to_depart",
                           json_object_is_type(flag, json_type_boolean) ? json_object_get(flag) : nullptr);
    return result;
}

Json catalog_children(json_object* parent, const char* const* levels, size_t count) {
    auto* children = json_object_object_get(parent, levels[0]);
    if (!json_object_is_type(children, json_type_array))
        throw std::runtime_error(std::string("missing catalog array: ") + levels[0]);
    Json result(json_object_new_array(), json_object_put);
    for (size_t i = 0; i < json_object_array_length(children); ++i) {
        auto* child = json_object_array_get_idx(children, i);
        auto projected = catalog_node(child);
        if (count > 1) {
            auto nested = catalog_children(child, levels + 1, count - 1);
            json_object_object_add(projected.get(), levels[1], json_object_get(nested.get()));
        }
        json_object_array_add(result.get(), json_object_get(projected.get()));
    }
    return result;
}

Json service_catalog(json_object* state, const std::string& source_url) {
    std::unique_ptr<xmlURI, decltype(&xmlFreeURI)> uri(xmlParseURI(source_url.c_str()), xmlFreeURI);
    if (!uri || !uri->path || !uri->server || std::string(uri->server) != "uslugi.yandex.ru")
        throw std::runtime_error("unsupported Yandex profile URL");
    const std::string path(uri->path);
    const auto dash = path.rfind('-');
    if (path.rfind("/profile/", 0) != 0 || path.find('/', 9) != std::string::npos ||
        dash == std::string::npos || dash <= 9 || dash + 1 == path.size() ||
        path.find_first_not_of("0123456789", dash + 1) != std::string::npos)
        throw std::runtime_error("missing numeric profile ID in URL");
    const std::string id = path.substr(dash + 1);
    auto* items = json_object_object_get(json_object_object_get(state, "workers"), "items");
    if (!json_object_is_type(items, json_type_object)) throw std::runtime_error("missing workers.items");
    json_object* selected = nullptr;
    json_object_object_foreach(items, key, worker) {
        (void)key;
        if (text_field(worker, "seoid") != id) continue;
        if (selected) throw std::runtime_error("ambiguous worker ID " + id);
        selected = worker;
    }
    if (!selected || text_field(selected, "seoname") != path.substr(9))
        throw std::runtime_error("no verified worker for " + path);
    const char* levels[] = {"occupations", "specializations", "services"};
    auto occupations = catalog_children(selected, levels, 3);
    Json result(json_object_new_object(), json_object_put);
    json_object_object_add(result.get(), "seoid", json_object_new_string(id.c_str()));
    json_object_object_add(result.get(), "occupations", json_object_get(occupations.get()));
    return result;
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
        "//script[normalize-space(@type)='application/ld+json'] | //script[@id='__PRELOADED_STATE__'] | "
        "//link[contains(concat(' ', normalize-space(translate(@rel,'ABCDEFGHIJKLMNOPQRSTUVWXYZ',"
        "'abcdefghijklmnopqrstuvwxyz')), ' '), ' canonical ')]";
    std::unique_ptr<xmlXPathObject, decltype(&xmlXPathFreeObject)> nodes(
        ctx ? xmlXPathEvalExpression(query, ctx.get()) : nullptr, xmlXPathFreeObject);
    if (!nodes || !nodes->nodesetval) { warn("cannot inspect HTML metadata"); return {}; }

    std::vector<YandexProfile> profiles;
    bool has_canonical = false;
    std::vector<xmlNode*> states;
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
        XmlString script_id(xmlGetProp(node, BAD_CAST "id"));
        if (xmlStrEqual(script_id.get(), BAD_CAST "__PRELOADED_STATE__")) {
            states.push_back(node);
            continue;
        }
        auto root = parse_script(node);
        if (!root) { warn("invalid JSON-LD"); continue; }
        collect_businesses(root.get(), profiles);
    }
    if (!has_canonical) warn("missing canonical URL");
    YandexProfile result;
    if (profiles.size() == 1) {
        result = profiles.front();
        if (!result.name) warn("LocalBusiness has no usable name");
        if (!result.description) warn("LocalBusiness has no usable description");
    } else {
        warn("expected one LocalBusiness, found " + std::to_string(profiles.size()));
    }
    if (states.size() == 1) {
        auto state = parse_script(states.front());
        if (!state) warn("invalid __PRELOADED_STATE__");
        else {
            try { result.service_catalog = service_catalog(state.get(), source_url); }
            catch (const std::runtime_error& e) { warn(e.what()); }
        }
    } else {
        warn("expected one __PRELOADED_STATE__, found " + std::to_string(states.size()));
    }
    return result;
}
