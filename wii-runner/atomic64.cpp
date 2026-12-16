#include <cstdint>

namespace {

volatile std::uint32_t g_atomic64_lock = 0;

class Guard {
public:
    Guard() {
        while (__sync_lock_test_and_set(&g_atomic64_lock, 1u))
            while (g_atomic64_lock) __asm__ volatile("or 27,27,27" ::: "memory");
    }
    ~Guard() { __sync_lock_release(&g_atomic64_lock); }
};

} // namespace

// Broadway is a 32-bit PowerPC. GCC lowers its 64-bit std::atomic operations to
// these libatomic entry points, which the standard Wii toolchain does not ship.
// Serialize the rare shared 64-bit counters with a native 32-bit reservation lock.
extern "C" std::uint64_t __atomic_load_8(const volatile void *pointer, int) {
    Guard guard;
    return *static_cast<const volatile std::uint64_t *>(pointer);
}

extern "C" void __atomic_store_8(volatile void *pointer, std::uint64_t value, int) {
    Guard guard;
    *static_cast<volatile std::uint64_t *>(pointer) = value;
}

extern "C" std::uint64_t __atomic_fetch_add_8(volatile void *pointer, std::uint64_t value, int) {
    Guard guard;
    auto *slot = static_cast<volatile std::uint64_t *>(pointer);
    const std::uint64_t previous = *slot;
    *slot = previous + value;
    return previous;
}
