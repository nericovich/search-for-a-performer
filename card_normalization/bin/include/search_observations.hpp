#pragma once
#include <filesystem>
#include <iosfwd>
#include <json-c/json.h>
#include <map>
#include <memory>
#include <set>
#include <string>
#include <vector>

using MetadataTable = std::map<std::string, std::map<std::string, std::string>>;
class SearchObservations {
    using Object = std::shared_ptr<json_object>;
    std::map<std::string, std::vector<Object>> by_card_;
    std::filesystem::path input_;
    std::vector<Object> records_;

  public:
    void load(const std::filesystem::path &input, const std::filesystem::path &archive,
              const MetadataTable &scenarios);
    void write(std::ostream &output, const std::set<std::string> &accepted_ids, const MetadataTable &markup) const;
    void attach(json_object *card, const std::string &row_id) const;
};
