#pragma once

#include <cstddef>
#include <cstdio>
#include <cstring>

namespace ps2wii {

// The runner holds its trace lock when writing or visiting records. Preserve
// early I/O checkpoints as they leave the ring so different length runs can
// still be compared. A checkpoint is always in at most one of the two arrays.
template <std::size_t Events = 256, std::size_t Checkpoints = 32>
class TraceHistory {
    static_assert(Events && Checkpoints);
    static constexpr std::size_t bytes = 256;
    char events[Events][bytes]{};
    char initial[Checkpoints][bytes]{};
    std::size_t next{}, count{}, saved{};

public:
    bool empty() const { return !count; }

    void append(const char *stage) {
        auto &slot = events[next];
        constexpr char prefix[] = "activity frame=";
        if (count < Events) {
            ++count;
        } else if (saved < Checkpoints && std::strncmp(slot, prefix, sizeof prefix - 1) == 0) {
            std::memcpy(initial[saved++], slot, bytes);
        }
        std::snprintf(slot, bytes, "%s", stage);
        next = (next + 1) % Events;
    }

    template <class Emit>
    void visit(Emit emit) const {
        for (std::size_t i = 0; i < saved; ++i) emit(initial[i]);
        const auto first = count == Events ? next : 0;
        for (std::size_t i = 0; i < count; ++i) emit(events[(first + i) % Events]);
    }
};

}  // namespace ps2wii
