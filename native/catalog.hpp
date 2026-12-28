#pragma once
#include <cstddef>
#include <string>

namespace p2pxiv {
inline constexpr std::size_t max_request = 2 * 1024 * 1024;
std::string catalog_request(const std::string& request);
}
