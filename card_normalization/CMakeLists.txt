cmake_minimum_required(VERSION 3.16)
project(card_normalization LANGUAGES CXX)
find_package(json-c CONFIG REQUIRED)
find_package(LibXml2 REQUIRED)
add_executable(normalize_cards
    bin/src/main.cpp
    bin/src/platform_rules.cpp
    bin/src/yandex_profile.cpp
    bin/src/marketplace.cpp
    bin/src/search_observations.cpp
)
target_include_directories(normalize_cards PRIVATE bin/include)
target_compile_features(normalize_cards PRIVATE cxx_std_17)
target_link_libraries(normalize_cards PRIVATE json-c::json-c LibXml2::LibXml2)
