#pragma once

#include <filesystem>
#include <json-c/json.h>
#include <locale>
#include <string>

enum class QueryMatch { unavailable, match, mismatch };

QueryMatch apply_platform_rules(json_object* card, const std::string& platform,
                                const std::filesystem::path& source_path, const std::string& url,
                                const std::string* planned_query, const std::locale& locale);

bool uncertain_promotion(const std::string& platform, const std::string& label);
