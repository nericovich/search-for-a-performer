#pragma once

#include <filesystem>
#include <memory>
#include <json-c/json.h>
#include <optional>
#include <string>

struct YandexProfile {
    std::optional<std::string> name;
    std::optional<std::string> description;
    std::shared_ptr<json_object> service_catalog;
};

YandexProfile read_yandex_profile(const std::filesystem::path& html, const std::string& source_url);
