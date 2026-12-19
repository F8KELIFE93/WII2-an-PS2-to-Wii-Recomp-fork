#pragma once

#include <charconv>
#include <cstddef>
#include <string_view>

namespace ps2wii {

// ps2-native-recomp's VU dispatcher emits a 64-bit key and a byte PC.
// Validate the two hex fields separately from the literal suffix.
inline const char *vu_recording_directory(std::string_view name, std::size_t bytes) {
    if ((bytes != 4096 && bytes != 16384) || name.size() != 25 ||
        name[16] != '_' || name.substr(21) != ".bin") return nullptr;
    constexpr std::string_view hex = "0123456789abcdefABCDEF";
    if (name.substr(0, 16).find_first_not_of(hex) != std::string_view::npos) return nullptr;
    unsigned entry = 0;
    const auto end = name.data() + 21;
    const auto pc = std::from_chars(name.data() + 17, end, entry, 16);
    if (pc.ec != std::errc{} || pc.ptr != end || (entry & 7u) || entry >= bytes) return nullptr;
    return bytes == 4096 ? "vu0-recordings/" : "vu1-recordings/";
}

}  // namespace ps2wii
