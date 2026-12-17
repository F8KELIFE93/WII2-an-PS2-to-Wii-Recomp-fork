#pragma once

#include <array>
#include <atomic>
#include <cstdint>
#include <cstdio>

namespace ps2wii {

// A single gameplay thread records references, including hits and returns.
// The diagnostic thread can sample counters without suspending native execution.
// For A B C B A, sharing A's bank with either B or C would cost a reload.
// Count each intervening block once per reuse. Pair weights are a placement
// heuristic, not a prediction of the exact number of reads.
class OverlayProfile {
    static constexpr unsigned limit = 256;
    using Counter = std::atomic<std::uint32_t>;
    std::array<Counter, limit> ids{};
    // One counter per unordered pair keeps the diagnostic matrix under 128 KiB.
    std::array<Counter, limit * (limit - 1) / 2> conflicts{};
    std::array<unsigned, limit> recent{};
    Counter reads{}, references{};
    std::atomic<bool> truncated{false};
    Counter used{};

    static constexpr unsigned pair_index(unsigned a, unsigned b) {
        return a > b ? a * (a - 1) / 2 + b : b * (b - 1) / 2 + a;
    }

public:
    void touch(unsigned index, int &slot, bool loaded) {
        if (loaded) ++reads;
        ++references;
        unsigned pos = 0;
        if (slot < 0) {
            const unsigned next = used.load(std::memory_order_relaxed);
            if (next == limit) {
                truncated.store(true, std::memory_order_relaxed);
                return;
            }
            slot = pos = next;
            ids[next].store(index, std::memory_order_relaxed);
            used.store(next + 1, std::memory_order_release);
        } else {
            while (recent[pos] != static_cast<unsigned>(slot)) {
                const unsigned other = recent[pos++];
                auto &pair = conflicts[pair_index(other, static_cast<unsigned>(slot))];
                const auto count = pair.load(std::memory_order_relaxed);
                if (count != UINT32_MAX) pair.store(count + 1, std::memory_order_release);
            }
        }
        for (; pos; --pos) recent[pos] = recent[pos - 1];
        recent[0] = slot;
    }

    void write(std::FILE *file) const {
        if (!references.load()) return;
        std::fprintf(file, "overlay_totals references=%u reads=%u\n",
                     static_cast<unsigned>(references.load()), static_cast<unsigned>(reads.load()));
        if (truncated.load()) std::fprintf(file, "overlay_profile_truncated\n");
        // Only visit slots whose identifiers are already published.
        const unsigned count_used = used.load(std::memory_order_acquire);
        for (unsigned i = 0; i < count_used; ++i)
            for (unsigned j = i + 1; j < count_used; ++j) {
                const auto count = conflicts[pair_index(i, j)].load(std::memory_order_acquire);
                if (count)
                    std::fprintf(file, "overlay_pair %u %u %u\n", static_cast<unsigned>(ids[i].load()),
                                 static_cast<unsigned>(ids[j].load()), static_cast<unsigned>(count));
            }
    }
};

}  // namespace ps2wii
