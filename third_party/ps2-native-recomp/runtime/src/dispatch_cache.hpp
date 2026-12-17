#pragma once

#include <cstdint>

namespace ps2 {
// Discard cached window-to-native-code matches after the guest invalidates its
// instruction cache. Retain compiled libraries; their checks select the new image.
void invalidate_window_instances();
#if defined(PS2WII_WII) && defined(PS2WII_BOOT_DIAGNOSTICS)
const char *diagnostic_module(std::uint32_t pc, std::uint32_t &base);
#endif
}
