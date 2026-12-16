#pragma once

#if defined(PS2WII_WII)
#include <ogc/lwp.h>
#else
#include <pthread.h>
#endif

#include <atomic>
#include <cstdlib>
#include <new>
#include <utility>

#if defined(PS2WII_WII) && defined(PS2WII_BOOT_DIAGNOSTICS)
extern "C" void ps2wii_trace_stage(const char *stage);
#define PS2WII_TLS_TRACE(stage) ps2wii_trace_stage(stage)
#else
#define PS2WII_TLS_TRACE(stage) ((void)0)
#endif

namespace ps2wii {

// The Wii runtime has no usable ELF TLS or pthread-key support. Key per-thread
// values by libogc's LWP handle instead. The Wii runner keeps a small stable set
// of host threads for the lifetime of one game launch.
template <class T>
class ThreadLocal final {
public:
    explicit ThreadLocal(T initial = T{}) : initial_(std::move(initial)) {}

    ~ThreadLocal() {
#if defined(PS2WII_WII)
        for (Slot &slot : slots_) delete slot.value;
#else
        if (key_state_.load(std::memory_order_acquire) == 2) pthread_key_delete(key_);
#endif
    }

    ThreadLocal(const ThreadLocal &) = delete;
    ThreadLocal &operator=(const ThreadLocal &) = delete;

    T &get() { return *get_pointer(); }
    const T &get() const { return *get_pointer(); }

    operator T &() { return get(); }
    operator const T &() const { return get(); }

    T *operator&() { return &get(); }
    const T *operator&() const { return &get(); }

    ThreadLocal &operator=(const T &value) {
        get() = value;
        return *this;
    }

    ThreadLocal &operator=(T &&value) {
        get() = std::move(value);
        return *this;
    }

private:
#if defined(PS2WII_WII)
    static constexpr std::size_t kLwpSlots = 32;
    static constexpr lwp_t kSlotInitializing = LWP_THREAD_NULL;

    struct Slot {
        std::atomic<lwp_t> owner{0};
        T *value = nullptr;
    };

    T *get_pointer() const {
        const lwp_t thread = LWP_GetSelf();
        const lwp_t owner_key = thread + 1u;  // zero means free; all-ones marks a slot being initialized
        if (thread == LWP_THREAD_NULL || owner_key == kSlotInitializing) {
            PS2WII_TLS_TRACE("tls_invalid_lwp_handle");
            std::abort();
        }

        for (Slot &slot : slots_) {
            const lwp_t owner = slot.owner.load(std::memory_order_acquire);
            if (owner == owner_key) return slot.value;
            if (owner != 0) continue;

            lwp_t expected = 0;
            if (!slot.owner.compare_exchange_strong(expected, kSlotInitializing, std::memory_order_acq_rel)) continue;
            T *value = new (std::nothrow) T(initial_);
            if (!value) {
                slot.owner.store(0, std::memory_order_release);
                PS2WII_TLS_TRACE("tls_value_allocation_failed");
                std::abort();
            }
            slot.value = value;
            slot.owner.store(owner_key, std::memory_order_release);
            PS2WII_TLS_TRACE("tls_slot_created");
            return value;
        }

        PS2WII_TLS_TRACE("tls_slots_exhausted");
        std::abort();
    }

    mutable Slot slots_[kLwpSlots]{};
#else
    static void destroy_value(void *value) {
        delete static_cast<T *>(value);
    }

    void ensure_key() const {
        auto state = key_state_.load(std::memory_order_acquire);
        if (state == 2) return;

        unsigned char expected = 0;
        if (key_state_.compare_exchange_strong(expected, 1, std::memory_order_acq_rel)) {
            const int result = pthread_key_create(&key_, &destroy_value);
            if (result != 0) {
                key_state_.store(3, std::memory_order_release);
                std::abort();
            }
            key_state_.store(2, std::memory_order_release);
            return;
        }

        do {
            state = key_state_.load(std::memory_order_acquire);
        } while (state == 1);
        if (state != 2) std::abort();
    }

    T *get_pointer() const {
        ensure_key();
        if (void *value = pthread_getspecific(key_)) return static_cast<T *>(value);

        T *value = new (std::nothrow) T(initial_);
        if (!value || pthread_setspecific(key_, value) != 0) {
            delete value;
            std::abort();
        }
        return value;
    }

    mutable pthread_key_t key_{};
    mutable std::atomic<unsigned char> key_state_{0};
#endif

    T initial_;
};

} // namespace ps2wii

#undef PS2WII_TLS_TRACE
