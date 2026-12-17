#pragma once

#include <algorithm>
#include <array>
#include <cstdint>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace ps2wii {

struct OverlayUnit {
    std::string module;
    std::uint32_t index = 0;
    std::uint32_t chunk_slot = 0;  // Resolved table position, not a module-local chunk number.
    std::uint32_t offset = 0;
};

// The index lives in resident memory. Cache metadata only, never a pointer to
// executable bytes in a bank that can be evicted during a nested call.
class OverlayLookup {
    std::vector<OverlayUnit> units;
    std::array<const OverlayUnit *, 128> recent{};

public:
    OverlayLookup() = default;
    OverlayLookup(const OverlayLookup &) = delete;
    OverlayLookup &operator=(const OverlayLookup &) = delete;

    bool initialize(std::vector<OverlayUnit> entries) {
        if (entries.empty() || !units.empty()) return false;
        std::sort(entries.begin(), entries.end(), [](const auto &a, const auto &b) {
            return a.module != b.module ? a.module < b.module : a.index < b.index;
        });
        if (std::adjacent_find(entries.begin(), entries.end(), [](const auto &a, const auto &b) {
                return a.module == b.module && a.index == b.index;
            }) != entries.end()) return false;
        units = std::move(entries);
        return true;
    }

    const OverlayUnit *find(std::string_view module, std::uint32_t index) {
        auto &slot = recent[index % recent.size()];
        if (slot && slot->index == index && slot->module == module) return slot;
        auto it = std::lower_bound(units.begin(), units.end(), std::pair{module, index},
            [](const OverlayUnit &unit, const auto &key) {
                const int order = unit.module.compare(key.first);
                return order < 0 || (order == 0 && unit.index < key.second);
            });
        if (it == units.end() || it->index != index || it->module != module) return nullptr;
        slot = &*it;
        return slot;
    }
};

}  // namespace ps2wii
