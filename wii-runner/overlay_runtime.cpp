#include "ps2wii/overlay_dispatch.hpp"

#include "ps2/generated.hpp"
#include "ps2/system.hpp"

#include <ogc/cache.h>
#include <ogc/lwp.h>
#include <ogc/system.h>

#include <algorithm>
#include <array>
#include <cstdio>
#include <cstring>
#include <string>
#include <utility>
#include <vector>

#if defined(PS2WII_BOOT_DIAGNOSTICS)
#include "ps2wii/overlay_profile.hpp"
extern "C" void ps2wii_trace_sync(const char *stage);
extern "C" void ps2wii_trace_stage(const char *stage);
#endif

namespace ps2wii {
namespace {

constexpr std::size_t kHeaderBytes = 24;
constexpr std::size_t kLegacyChunkBytes = 176;
constexpr std::size_t kChunkRecordBytes = 180;
constexpr std::size_t kUnitRecordBytes = 76;
constexpr std::uint32_t kMaxChunks = 4096;
constexpr std::uint32_t kMaxUnits = 65536;
constexpr std::size_t kModuleNameBytes = 64;
constexpr std::size_t kFilenameBytes = 96;

struct Chunk {
    std::string module;
    std::uint32_t index = 0;
    std::uint32_t bytes = 0;
    std::uint32_t memory_bytes = 0;
    std::uint32_t crc = 0;
    std::uint32_t offset = 0;
    bool resident = false;
#if defined(PS2WII_BOOT_DIAGNOSTICS)
    bool traced = false;
    int profile_slot = -1;
#endif
    std::string filename;
};

struct Unit {
    std::string module;
    std::uint32_t index = 0;
    std::uint32_t chunk = 0;
    std::uint32_t offset = 0;
};

std::string g_root;
std::vector<Chunk> g_chunks;
std::vector<Unit> g_units;
std::ptrdiff_t g_loaded_chunk = -1;
std::uint32_t g_active_overlay_calls = 0;
bool g_ready = false;
#if defined(PS2WII_BOOT_DIAGNOSTICS)
OverlayProfile g_profile;
#endif

std::uint32_t be32(const std::uint8_t *p) {
    return (static_cast<std::uint32_t>(p[0]) << 24) |
           (static_cast<std::uint32_t>(p[1]) << 16) |
           (static_cast<std::uint32_t>(p[2]) << 8) |
           static_cast<std::uint32_t>(p[3]);
}

bool read_exact(std::FILE *file, void *buffer, std::size_t bytes) {
    return std::fread(buffer, 1, bytes, file) == bytes;
}

bool fixed_string(const std::uint8_t *data, std::size_t capacity, std::string &out) {
    const auto *end = static_cast<const std::uint8_t *>(std::memchr(data, 0, capacity));
    if (!end || end == data) return false;
    out.assign(reinterpret_cast<const char *>(data), static_cast<std::size_t>(end - data));
    return true;
}

bool valid_relative_filename(const std::string &name) {
    if (name.empty() || name.front() == '/' || name.front() == '\\') return false;
    if (name.find(':') != std::string::npos || name.find('\\') != std::string::npos) return false;
    std::size_t at = 0;
    while (at <= name.size()) {
        const std::size_t slash = name.find('/', at);
        const std::string part = name.substr(at, slash == std::string::npos ? name.size() - at : slash - at);
        if (part.empty() || part == "." || part == "..") return false;
        if (slash == std::string::npos) break;
        at = slash + 1;
    }
    return true;
}

std::uint32_t crc32(const std::uint8_t *data, std::size_t bytes) {
    static constexpr auto table = [] {
        std::array<std::uint32_t, 256> values{};
        for (std::uint32_t i = 0; i < values.size(); ++i) {
            auto value = i;
            for (unsigned bit = 0; bit < 8; ++bit)
                value = (value >> 1) ^ (0xEDB88320u & (0u - (value & 1u)));
            values[i] = value;
        }
        return values;
    }();
    std::uint32_t crc = 0xFFFFFFFFu;
    for (std::size_t i = 0; i < bytes; ++i)
        crc = (crc >> 8) ^ table[(crc ^ data[i]) & 255u];
    return ~crc;
}

bool same_chunk(const Chunk &a, const std::string &module, std::uint32_t index) {
    return a.module == module && a.index == index;
}

std::ptrdiff_t find_chunk(const std::string &module, std::uint32_t index) {
    for (std::size_t i = 0; i < g_chunks.size(); ++i)
        if (same_chunk(g_chunks[i], module, index)) return static_cast<std::ptrdiff_t>(i);
    return -1;
}

const Unit *find_unit(const std::string &module, std::uint32_t index) {
    const auto key = std::pair{module.c_str(), index};
    const auto found = std::lower_bound(g_units.begin(), g_units.end(), key, [](const Unit &unit, const auto &value) {
        const int module_order = unit.module.compare(value.first);
        return module_order < 0 || (module_order == 0 && unit.index < value.second);
    });
    return found != g_units.end() && found->module == module && found->index == index ? &*found : nullptr;
}

bool load_chunk(std::size_t index, std::string &error) {
    if (index >= g_chunks.size()) {
        error = "overlay index points outside the chunk table";
        return false;
    }
    if (g_loaded_chunk == static_cast<std::ptrdiff_t>(index)) return true;
    Chunk &chunk = g_chunks[index];
    if (chunk.resident) {
        g_loaded_chunk = static_cast<std::ptrdiff_t>(index);
#if defined(PS2WII_BOOT_DIAGNOSTICS)
        g_profile.touch(index, chunk.profile_slot, false);
        static bool first_hit = true;
        if (first_hit) {
            first_hit = false;
            ps2wii_trace_stage("overlay_resident_reuse");
        }
#endif
        return true;
    }
    if (!valid_relative_filename(chunk.filename) || chunk.bytes == 0 || chunk.bytes > chunk.memory_bytes ||
        chunk.offset >= overlay::kSlotBytes || chunk.memory_bytes > overlay::kSlotBytes - chunk.offset) {
        error = "overlay chunk metadata is invalid";
        return false;
    }
    const std::string path = g_root + chunk.filename;
#if defined(PS2WII_BOOT_DIAGNOSTICS)
    static unsigned loads = 0;
    ++loads;
    const bool trace = !chunk.traced || loads <= 12 || !(loads & (loads - 1));
    if (trace) {
        chunk.traced = true;
        int victim = -1;
        for (std::size_t other = 0; other < g_chunks.size(); ++other)
            if (g_chunks[other].resident && g_chunks[other].offset == chunk.offset)
                victim = static_cast<int>(other);
        char stage[112];
        std::snprintf(stage, sizeof stage, "overlay_load n=%u index=%u offset=%08X bytes=%u depth=%u evicted=%d",
                      loads, static_cast<unsigned>(index), chunk.offset, chunk.bytes, g_active_overlay_calls, victim);
        ps2wii_trace_stage(stage);
    }
#endif
    std::FILE *file = std::fopen(path.c_str(), "rb");
    if (!file) {
        error = "cannot open " + path;
        return false;
    }
    if (std::fseek(file, 0, SEEK_END) != 0) {
        std::fclose(file);
        error = "cannot seek " + path;
        return false;
    }
    const long file_bytes = std::ftell(file);
    if (file_bytes < 0 || static_cast<std::uint32_t>(file_bytes) != chunk.bytes || std::fseek(file, 0, SEEK_SET) != 0) {
        std::fclose(file);
        error = "overlay file size does not match its index: " + path;
        return false;
    }

    auto *slot = reinterpret_cast<std::uint8_t *>(static_cast<std::uintptr_t>(overlay::kSlotBase) + chunk.offset);
    // Invalidate before the first write. A failed read can still damage a
    // suspended caller, which must then be restored by the trampoline.
    for (auto &other : g_chunks)
        if (other.resident && other.offset < chunk.offset + chunk.memory_bytes &&
            chunk.offset < other.offset + other.memory_bytes)
            other.resident = false;
    g_loaded_chunk = -1;
    const std::size_t read = std::fread(slot, 1, chunk.bytes, file);
    const int extra = std::fgetc(file);
    const bool io_ok = read == chunk.bytes && extra == EOF && !std::ferror(file);
    std::fclose(file);
    if (!io_ok) {
        error = "short or failed read for " + path;
        return false;
    }
    if (crc32(slot, chunk.bytes) != chunk.crc) {
        error = "overlay checksum mismatch: " + path;
        return false;
    }
    std::memset(slot + chunk.bytes, 0, chunk.memory_bytes - chunk.bytes);
    DCFlushRange(slot, chunk.memory_bytes);
    ICInvalidateRange(slot, chunk.memory_bytes);
    chunk.resident = true;
    g_loaded_chunk = static_cast<std::ptrdiff_t>(index);
#if defined(PS2WII_BOOT_DIAGNOSTICS)
    g_profile.touch(index, chunk.profile_slot, true);
    if (trace) ps2wii_trace_stage("overlay_loaded");
#endif
    return true;
}

void stop_overlay(ps2::Cpu &cpu, const std::string &reason) {
    ps2::stop(cpu, cpu.pc, reason.c_str());
}

}  // namespace

bool initialize_overlay_runtime(const std::string &game_root, std::string &error) {
    if (g_ready) {
        error = "overlay runtime was initialized more than once";
        return false;
    }
    if (game_root.empty()) {
        error = "game root path is empty";
        return false;
    }
    std::string root = game_root;
    if (root.back() != '/' && root.back() != '\\') root.push_back('/');
    const std::string index_path = root + overlay::kIndexFilename;
    std::FILE *file = std::fopen(index_path.c_str(), "rb");
    if (!file) {
        error = "overlay index not found: " + index_path;
        return false;
    }
    std::array<std::uint8_t, kHeaderBytes> header{};
    if (!read_exact(file, header.data(), header.size())) {
        std::fclose(file);
        error = "overlay index header is truncated";
        return false;
    }
    const auto version = be32(header.data() + 4);
    const std::size_t chunk_record_bytes = version == 1 ? kLegacyChunkBytes : kChunkRecordBytes;
    if (std::memcmp(header.data(), "P2WI", 4) != 0 || (version != 1 && version != overlay::kIndexVersion) ||
        be32(header.data() + 8) != overlay::kSlotBase || be32(header.data() + 12) != overlay::kSlotBytes) {
        std::fclose(file);
        error = "overlay index format or Wii memory layout does not match this build";
        return false;
    }
    const std::uint32_t chunk_count = be32(header.data() + 16);
    const std::uint32_t unit_count = be32(header.data() + 20);
    if (chunk_count == 0 || chunk_count > kMaxChunks || unit_count == 0 || unit_count > kMaxUnits) {
        std::fclose(file);
        error = "overlay index record counts are outside supported bounds";
        return false;
    }
    if (std::fseek(file, 0, SEEK_END) != 0) {
        std::fclose(file);
        error = "cannot size overlay index";
        return false;
    }
    const long index_bytes = std::ftell(file);
    const std::uint64_t expected = kHeaderBytes + static_cast<std::uint64_t>(chunk_count) * chunk_record_bytes +
                                   static_cast<std::uint64_t>(unit_count) * kUnitRecordBytes;
    if (index_bytes < 0 || static_cast<std::uint64_t>(index_bytes) != expected || std::fseek(file, kHeaderBytes, SEEK_SET) != 0) {
        std::fclose(file);
        error = "overlay index length does not match its record counts";
        return false;
    }

    std::vector<Chunk> chunks;
    std::vector<Unit> units;
    chunks.reserve(chunk_count);
    units.reserve(unit_count);
    std::array<std::uint8_t, kChunkRecordBytes> chunk_record{};
    for (std::uint32_t i = 0; i < chunk_count; ++i) {
        if (!read_exact(file, chunk_record.data(), chunk_record_bytes)) {
            std::fclose(file);
            error = "overlay chunk table is truncated";
            return false;
        }
        Chunk chunk;
        if (!fixed_string(chunk_record.data(), kModuleNameBytes, chunk.module) ||
            !fixed_string(chunk_record.data() + 80, kFilenameBytes, chunk.filename)) {
            std::fclose(file);
            error = "overlay chunk has an invalid name or path";
            return false;
        }
        chunk.index = be32(chunk_record.data() + 64);
        chunk.bytes = be32(chunk_record.data() + 68);
        chunk.memory_bytes = be32(chunk_record.data() + 72);
        chunk.crc = be32(chunk_record.data() + 76);
        chunk.offset = version == 1 ? 0 : be32(chunk_record.data() + kLegacyChunkBytes);
        if (!valid_relative_filename(chunk.filename) || chunk.bytes == 0 || chunk.bytes > chunk.memory_bytes ||
            (chunk.offset & 31u) || chunk.offset >= overlay::kSlotBytes ||
            chunk.memory_bytes > overlay::kSlotBytes - chunk.offset) {
            std::fclose(file);
            error = "overlay chunk metadata is invalid or duplicated";
            return false;
        }
        if (std::any_of(chunks.begin(), chunks.end(), [&](const Chunk &item) { return same_chunk(item, chunk.module, chunk.index); })) {
            std::fclose(file);
            error = "overlay chunk metadata is duplicated";
            return false;
        }
        chunks.push_back(std::move(chunk));
    }

    std::array<std::uint8_t, kUnitRecordBytes> unit_record{};
    for (std::uint32_t i = 0; i < unit_count; ++i) {
        if (!read_exact(file, unit_record.data(), unit_record.size())) {
            std::fclose(file);
            error = "overlay unit table is truncated";
            return false;
        }
        Unit unit;
        if (!fixed_string(unit_record.data(), kModuleNameBytes, unit.module)) {
            std::fclose(file);
            error = "overlay unit has an invalid module name";
            return false;
        }
        unit.index = be32(unit_record.data() + 64);
        unit.chunk = be32(unit_record.data() + 68);
        unit.offset = be32(unit_record.data() + 72);
        const auto chunk = std::find_if(chunks.begin(), chunks.end(), [&](const Chunk &item) {
            return same_chunk(item, unit.module, unit.chunk);
        });
        if (chunk == chunks.end() || unit.offset >= chunk->bytes || (unit.offset & 3u)) {
            std::fclose(file);
            error = "overlay unit points outside its code chunk or is duplicated";
            return false;
        }
        units.push_back(std::move(unit));
    }
    std::sort(units.begin(), units.end(), [](const Unit &a, const Unit &b) {
        return a.module != b.module ? a.module < b.module : a.index < b.index;
    });
    if (std::adjacent_find(units.begin(), units.end(), [](const Unit &a, const Unit &b) {
            return a.module == b.module && a.index == b.index;
        }) != units.end()) {
        std::fclose(file);
        error = "overlay unit metadata is duplicated";
        return false;
    }
    const int trailing = std::fgetc(file);
    const bool eof_ok = trailing == EOF && !std::ferror(file);
    std::fclose(file);
    if (!eof_ok) {
        error = "overlay index contains unexpected trailing data";
        return false;
    }

    g_root = std::move(root);
    g_chunks = std::move(chunks);
    g_units = std::move(units);
    g_loaded_chunk = -1;
    g_ready = true;
    return true;
}

#if defined(PS2WII_BOOT_DIAGNOSTICS)
void write_overlay_profile(std::FILE *file) { g_profile.write(file); }
#endif

void invoke_overlay_unit(const char *module, std::uint32_t unit_index, ps2::Cpu &cpu,
                         std::uint32_t entry, std::uint32_t depth) {
    if (!g_ready || !module) {
        stop_overlay(cpu, "native overlay runtime is not initialized");
        return;
    }
    const Unit *unit = find_unit(module, unit_index);
    if (!unit) {
        char reason[128];
        std::snprintf(reason, sizeof reason, "no native PPC overlay for %s unit 0x%04X", module, unit_index);
        stop_overlay(cpu, reason);
        return;
    }
    const std::ptrdiff_t chunk_index = find_chunk(unit->module, unit->chunk);
    if (chunk_index < 0) {
        stop_overlay(cpu, "native overlay unit references a missing chunk");
        return;
    }

    const bool has_overlay_caller = g_active_overlay_calls != 0;
    const std::ptrdiff_t caller_chunk = g_loaded_chunk;
    if (has_overlay_caller && caller_chunk < 0) {
        stop_overlay(cpu, "nested native overlay call has no restorable caller chunk");
        return;
    }
    std::string error;
    if (!load_chunk(static_cast<std::size_t>(chunk_index), error)) {
        if (has_overlay_caller && caller_chunk >= 0) {
            std::string restore_error;
            if (!load_chunk(static_cast<std::size_t>(caller_chunk), restore_error)) {
                ps2::halt("overlay load failed and the suspended caller could not be restored: " + restore_error);
                for (;;) LWP_YieldThread();
            }
        }
        stop_overlay(cpu, "native PPC overlay load failed: " + error);
        return;
    }

    const auto address = static_cast<std::uintptr_t>(overlay::kSlotBase) +
                         g_chunks[static_cast<std::size_t>(chunk_index)].offset + unit->offset;
    auto function = reinterpret_cast<ps2::UnitFn>(address);
    ++g_active_overlay_calls;
    function(cpu, entry, depth);
#if defined(PS2WII_BOOT_DIAGNOSTICS)
    static bool first_return = true;
    if (first_return) {
        first_return = false;
        char stage[144];
        std::snprintf(stage, sizeof stage, "overlay_return module=%.64s unit=%u entry=%u address=%08X",
                      module, unit_index, entry, static_cast<unsigned>(address));
        ps2wii_trace_sync(stage);
    }
#endif
    // The caller's native return address is inside its code chunk. Restore
    // that chunk while still in resident trampoline code, before returning
    // into the suspended function. Each nested call does the same on unwind.
    if (has_overlay_caller && caller_chunk >= 0 && caller_chunk != chunk_index) {
        std::string restore_error;
#if defined(PS2WII_BOOT_DIAGNOSTICS)
        const bool was_evicted = !g_chunks[caller_chunk].resident;
#endif
        if (!load_chunk(static_cast<std::size_t>(caller_chunk), restore_error)) {
            ps2::halt("overlay caller chunk could not be restored: " + restore_error);
            for (;;) LWP_YieldThread();
        }
#if defined(PS2WII_BOOT_DIAGNOSTICS)
        static bool logged_restore = false;
        if (was_evicted && !logged_restore) {
            logged_restore = true;
            ps2wii_trace_stage("overlay_caller_restored");
        }
#endif
    }
    --g_active_overlay_calls;
}

}  // namespace ps2wii
