#pragma once

#include <json-c/json.h>
#include <string>

inline void put(json_object* obj, const std::string& key, const std::string& value) {
    json_object_object_add(obj, key.c_str(), json_object_new_string_len(value.data(), static_cast<int>(value.size())));
}
inline void null_field(json_object* obj, const std::string& key) {
    json_object_object_add(obj, key.c_str(), nullptr);
}
