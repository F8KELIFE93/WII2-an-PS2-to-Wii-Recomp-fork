#pragma once

#include "ps2wii/overlay_config.hpp"
#include "ps2/generated.hpp"

#include <cstdint>
#include <cstdio>
#include <string>

namespace ps2wii {

bool initialize_overlay_runtime(const std::string &game_root, std::string &error);
#if defined(PS2WII_BOOT_DIAGNOSTICS)
void write_overlay_profile(std::FILE *file);
#endif

// Resident trampoline entry point. Its implementation must load the owning
// Wii PPC code chunk, call the translated unit, and restore any caller chunk
// before returning to code that may have been evicted.
void invoke_overlay_unit(const char *module, std::uint32_t unit, ps2::Cpu &cpu,
                         std::uint32_t entry, std::uint32_t depth);

}  // namespace ps2wii
