#include "marketplace.hpp"
#include <libxml/HTMLparser.h>
#include <libxml/xpath.h>
#include <json-c/json.h>

#include <climits>
#include <memory>
#include <stdexcept>
#include <vector>

namespace {
using std::string;
using Doc = std::unique_ptr<xmlDoc, decltype(&xmlFreeDoc)>;
using Json = std::unique_ptr<json_object, decltype(&json_object_put)>;
constexpr auto html_options = HTML_PARSE_NONET | HTML_PARSE_NOERROR | HTML_PARSE_NOWARNING;

string trim(const string& s) {
    auto start = s.find_first_not_of(" \r\n\t");
    if (start == string::npos) return {};
    return s.substr(start, s.find_last_not_of(" \r\n\t") - start + 1);
}

Doc document(const std::filesystem::path& path) {
    Doc doc(htmlReadFile(path.c_str(), "UTF-8", html_options), xmlFreeDoc);
    if (!doc) throw std::runtime_error("cannot parse HTML");
    return doc;
}

std::vector<xmlNode*> select(xmlNode* root, const char* expression) {
    std::unique_ptr<xmlXPathContext, decltype(&xmlXPathFreeContext)> ctx(
        xmlXPathNewContext(root->doc), xmlXPathFreeContext);
    if (!ctx) throw std::bad_alloc();
    std::unique_ptr<xmlXPathObject, decltype(&xmlXPathFreeObject)> result(
        xmlXPathNodeEval(root, BAD_CAST expression, ctx.get()), xmlXPathFreeObject);
    if (!result) throw std::runtime_error("invalid HTML selector");
    auto* nodes = result->nodesetval;
    if (!nodes || !nodes->nodeNr) return {};
    return {nodes->nodeTab, nodes->nodeTab + nodes->nodeNr};
}

void append_text(xmlNode* node, string& out) {
    if (node->type == XML_TEXT_NODE || node->type == XML_CDATA_SECTION_NODE) {
        if (node->content) out += reinterpret_cast<const char*>(node->content);
        return;
    }
    if (node->type != XML_ELEMENT_NODE && node->type != XML_ATTRIBUTE_NODE) return;
    bool block = xmlStrEqual(node->name, BAD_CAST "p") || xmlStrEqual(node->name, BAD_CAST "div") ||
                 xmlStrEqual(node->name, BAD_CAST "li");
    if (block && !out.empty() && out.back() != '\n') out += '\n';
    for (auto* child = node->children; child; child = child->next) append_text(child, out);
    if (xmlStrEqual(node->name, BAD_CAST "br") || (block && !out.empty() && out.back() != '\n')) out += '\n';
}

string text(xmlNode* node) {
    string out;
    append_text(node, out);
    return trim(out);
}

void unique_text(MarketplaceFields& fields, const char* key, xmlNode* root, const char* xpath) {
    auto nodes = select(root, xpath);
    if (nodes.size() == 1) {
        auto value = text(nodes.front());
        if (!value.empty()) fields.emplace(key, value);
    }
}

Json parse(const string& data) {
    if (data.size() >= INT_MAX) throw std::runtime_error("oversized embedded JSON");
    std::unique_ptr<json_tokener, decltype(&json_tokener_free)> tok(json_tokener_new(), json_tokener_free);
    if (!tok) throw std::bad_alloc();
    json_tokener_set_flags(tok.get(), JSON_TOKENER_STRICT | JSON_TOKENER_VALIDATE_UTF8);
    Json value(json_tokener_parse_ex(tok.get(), data.c_str(), static_cast<int>(data.size()) + 1), json_object_put);
    if (!value || json_tokener_get_error(tok.get()) != json_tokener_success ||
        json_tokener_get_parse_end(tok.get()) != data.size())
        throw std::runtime_error("invalid embedded JSON");
    return value;
}

string json_text(json_object* obj) {
    if (!json_object_is_type(obj, json_type_string)) return {};
    return string(json_object_get_string(obj), static_cast<size_t>(json_object_get_string_len(obj)));
}
string field(json_object* obj, const char* key) { return json_text(json_object_object_get(obj, key)); }

Json avito_state(xmlNode* root) {
    // Decode the two JSON layers as data; the saved script is never evaluated.
    const string prefix = "window.__staticRouterHydrationData = JSON.parse(";
    auto scripts = select(root, "//script[starts-with(normalize-space(.),'window.__staticRouterHydrationData = JSON.parse(')]");
    if (scripts.size() != 1) throw std::runtime_error("missing or ambiguous Avito page state");
    string js = text(scripts.front());
    if (!js.empty() && js.back() == ';') js.pop_back();
    if (js.compare(0, prefix.size(), prefix) != 0 || js.back() != ')')
        throw std::runtime_error("unsupported Avito page state");
    auto literal = parse(js.substr(prefix.size(), js.size() - prefix.size() - 1));
    return parse(json_text(literal.get()));
}
} // namespace

std::optional<std::string> avito_listing_id(string url) {
    url = url.substr(0, url.find_first_of("?#"));
    auto slash = url.rfind('/');
    auto sep = url.rfind('_');
    if (slash == string::npos || sep == string::npos || sep <= slash) return {};
    auto id = url.substr(sep + 1);
    if (id.empty() || id.find_first_not_of("0123456789") != string::npos) return {};
    return id;
}

MarketplaceFields read_profi(const std::filesystem::path& path, const string& profile_id) {
    auto doc = document(path);
    auto* root = xmlDocGetRootElement(doc.get());
    if (!root) throw std::runtime_error("empty HTML");
    xmlNode* selected = nullptr;
    for (auto* block : select(root, "//div[contains(@class,'Profile_desktop_mainBlock__')]")) {
        auto links = select(block, ".//a[@data-shmid='allReviewsLink' or @data-testid='allReviewsLink']/@href");
        if (links.size() != 1 || text(links.front()) != "/profile/" + profile_id + "/reviews/") continue;
        if (selected) throw std::runtime_error("ambiguous profileId " + profile_id);
        selected = block;
    }
    if (!selected) throw std::runtime_error("no uniquely linked profile block for " + profile_id);
    MarketplaceFields fields;
    unique_text(fields, "name", selected, ".//h1[@data-testid='profile_prep_name']");
    unique_text(fields, "description", selected,
                ".//*[@data-shmid='profileAboutTitle' or @data-testid='profileAboutTitle']"
                "/following-sibling::*[1][contains(@class,'ui-markdown-text__')]");
    return fields;
}

MarketplaceFields read_avito(const std::filesystem::path& path, const string& listing_id) {
    auto doc = document(path);
    auto* root = xmlDocGetRootElement(doc.get());
    if (!root) throw std::runtime_error("empty HTML");
    for (auto* href : select(root, "//link[@rel='canonical']/@href"))
        if (avito_listing_id(text(href)) != listing_id) throw std::runtime_error("canonical listing ID mismatch");
    auto state = avito_state(root);
    auto* loader = json_object_object_get(state.get(), "loaderData");
    auto* route = json_object_object_get(loader, "catalog-or-main-or-item");
    if (field(route, "type") == "notFound") {
        const auto message = trim(field(route, "message"));
        if (message == "Объявление закрыто." || message == "Объявление закрыто") {
            const auto pathname = field(json_object_object_get(route, "location"), "pathname");
            if (avito_listing_id(pathname) != listing_id)
                throw std::runtime_error("closed listing ID missing or different from URL");
            return {{"listing_unavailability_reason", "listing_closed"}};
        }
        throw std::runtime_error("notFound: " + message);
    }
    auto* buyer = json_object_object_get(route, "buyerItem");
    auto* item = json_object_object_get(buyer, "item");
    auto* id = json_object_object_get(item, "id");
    if (!json_object_is_type(id, json_type_int) || std::to_string(json_object_get_int64(id)) != listing_id)
        throw std::runtime_error("buyerItem.item.id missing or different from URL");
    MarketplaceFields fields;
    const auto title = field(item, "title");
    if (!trim(title).empty()) fields["listing_title"] = title;
    auto markup = field(item, "description");
    if (!markup.empty() && markup.size() < INT_MAX) {
        Doc fragment(htmlReadMemory(markup.data(), static_cast<int>(markup.size()), nullptr, "UTF-8", html_options),
                     xmlFreeDoc);
        if (fragment && xmlDocGetRootElement(fragment.get())) {
            auto description = text(xmlDocGetRootElement(fragment.get()));
            if (!description.empty()) fields["description"] = description;
        }
    }
    const auto name = field(json_object_object_get(buyer, "seller"), "name");
    if (!trim(name).empty()) fields["seller_name"] = name;
    const auto key = field(json_object_object_get(buyer, "favoriteSeller"), "userKey");
    if (!trim(key).empty())
        fields["seller_id"] = key;
    return fields;
}
