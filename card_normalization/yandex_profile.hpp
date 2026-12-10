#pragma once

#include <filesystem>
#include <optional>
#include <string>

struct YandexProfile {
    std::optional<std::string> name;
    std::optional<std::string> description;
};

YandexProfile read_yandex_profile(const std::filesystem::path& html, const std::string& source_url);
