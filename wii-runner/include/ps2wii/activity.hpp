#pragma once

#include <cstddef>
#include <cstdint>
#include <cstdio>

namespace ps2wii {

// Only the game thread touches these counters. Both totals span the entire
// process, so the trace ring can discard earlier samples without losing them.
struct Activity {
    std::uint32_t loads{}, reads{}, short_reads{};
    std::uint64_t loaded{}, received{}, offset{};

    void code_load(std::size_t bytes) {
        ++loads;
        loaded += bytes;
    }

    void disc_read(std::uint64_t at, std::size_t requested, std::size_t got) {
        if (!requested) return;
        ++reads;
        received += got;
        offset = at;
        if (got < requested) ++short_reads;
    }

    void report(std::uint32_t frame, std::uint32_t dispatches, void (*emit)(const char *)) const {
        char line[256];
        std::snprintf(line, sizeof line,
            "activity frame=%u dispatch=%u loads=%u code_bytes=%llu reads=%u disc_bytes=%llu short=%u last_offset=%llu",
            frame, dispatches, loads, static_cast<unsigned long long>(loaded), reads,
            static_cast<unsigned long long>(received), short_reads, static_cast<unsigned long long>(offset));
        emit(line);
    }
};

inline Activity activity;

}  // namespace ps2wii
