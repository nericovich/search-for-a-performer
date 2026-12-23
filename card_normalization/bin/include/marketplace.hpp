#pragma once

#include <filesystem>
#include <map>
#include <optional>
#include <string>

// Return only verified fields. The caller initializes the JSONL schema to null.
using MarketplaceFields = std::map<std::string, std::string>;
std::optional<std::string> avito_listing_id(std::string url);
MarketplaceFields read_profi(const std::filesystem::path& path, const std::string& profile_id);
MarketplaceFields read_avito(const std::filesystem::path& path, const std::string& listing_id);
