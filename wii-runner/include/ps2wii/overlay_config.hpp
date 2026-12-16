#pragma once

#include <cstdint>

namespace ps2wii::overlay {

// The linker may divide this fixed reservation into independent code banks.
inline constexpr std::uint32_t kMem2UsableEnd = 0x933E0000u;
inline constexpr std::uint32_t kSlotBytes = 17u * 1024u * 1024u;
inline constexpr std::uint32_t kSlotBase = kMem2UsableEnd - kSlotBytes;
inline constexpr std::uint32_t kIndexVersion = 2u;
inline constexpr char kIndexFilename[] = "overlays.idx";

}  // namespace ps2wii::overlay
