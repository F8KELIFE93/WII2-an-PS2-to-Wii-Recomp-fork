#include "ps2/vu.hpp"

// Keep this call across an object boundary. devkitPPC warns that the
// convention for passing and returning these vectors is compiler-specific.
ps2::u32x4 ps2wii_vector_round_trip(ps2::u32x4 value, ps2::u32x4 replacement, unsigned dest) {
    const auto mask = ps2::vu::v4::lanes(dest);
    return (ps2::vu::v4::flush(value) & mask) | (replacement & ~mask);
}
