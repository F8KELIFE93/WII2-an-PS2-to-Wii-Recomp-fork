#pragma once

#include "ps2wii/input.hpp"
#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstring>
#include <string_view>

namespace ps2wii::input {

enum class Primary : std::uint8_t { Auto, Remote, GameCube };
enum class Aim : std::uint8_t { Stick, IR, MotionPlus };

struct GyroAxis {
    unsigned axis{};
    int center{}, span{};

    float read(const ControllerState &state) const {
        const int value = axis == 0 ? state.gyro_x : axis == 1 ? state.gyro_y : state.gyro_z;
        return span ? std::clamp(float(value - center) / span, -1.0f, 1.0f) : 0.0f;
    }
};

struct Controls {
    Primary primary = Primary::Remote;
    Aim aim = Aim::Stick;
    unsigned trigger = 16; // 16 disables a binding
    bool board = false;
    GyroAxis horizontal{}, vertical{};
    std::uint8_t bindings[16]{0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15};
};

inline bool decode_controls(const std::uint8_t *bytes, std::size_t size, std::string_view boot, Controls &out) {
    // tools.input_profile emits a fixed prefix followed by the exact boot argument.
    if (boot.empty() || boot.size() > 255 || size != 34 + boot.size() ||
        std::memcmp(bytes, "P2C1", 4) || std::memcmp(bytes + 34, boot.data(), boot.size()) ||
        bytes[4] > 2 || bytes[5] > 2 || bytes[6] > 16 || bytes[7] > 1 ||
        (bytes[4] == 2 && (bytes[5] || bytes[6] != 16))) return false;
    Controls p;
    p.primary = static_cast<Primary>(bytes[4]);
    p.aim = static_cast<Aim>(bytes[5]);
    p.trigger = bytes[6];
    p.board = bytes[7];
    const auto signed16 = [&](unsigned i) {
        const int raw = bytes[i] * 256 + bytes[i + 1];
        return raw >= 32768 ? raw - 65536 : raw;
    };
    p.horizontal = {bytes[8], signed16(9), signed16(11)};
    p.vertical = {bytes[13], signed16(14), signed16(16)};
    if (p.aim == Aim::MotionPlus && (p.horizontal.axis > 2 || p.vertical.axis > 2 ||
        p.horizontal.axis == p.vertical.axis || !p.horizontal.span || !p.vertical.span)) return false;
    for (unsigned i = 0; i < 16; ++i) {
        if (bytes[18 + i] > 16) return false;
        p.bindings[i] = bytes[18 + i];
    }
    out = p;
    return true;
}

inline Config input_config(const Controls &p) {
    Config config;
    config.enable_ir = p.aim == Aim::IR;
    config.enable_motion_plus = p.aim == Aim::MotionPlus;
    config.wii_zapper_profile = p.trigger < 16;
    return config;
}

inline bool primary_is_remote(const Controls &p, const ControllerState &remote) {
    return p.primary == Primary::Remote || (p.primary == Primary::Auto && remote.connected);
}

inline ControllerState map_primary(const Controls &p, ControllerState state, bool remote,
                                   const BalanceBoardState &board) {
    if (!state.connected) return {};
    const bool trigger = remote && state.zapper_trigger && p.trigger < 16;
    const unsigned held = trigger ? state.buttons & ~Circle : state.buttons;
    state.buttons = trigger ? 1u << p.trigger : 0;
    float left = 0, right = 0;
    for (unsigned i = 0; i < 16; ++i) {
        if (!(held & (1u << i)) || p.bindings[i] >= 16) continue;
        const unsigned dest = 1u << p.bindings[i];
        state.buttons |= dest;
        const auto force = i == 6 ? state.l2_analog : i == 7 ? state.r2_analog : 1.0f;
        if (dest == L2) left = std::max(left, force);
        if (dest == R2) right = std::max(right, force);
    }
    state.l2_analog = left > 0 ? left : (state.buttons & L2 ? 1.0f : 0.0f);
    state.r2_analog = right > 0 ? right : (state.buttons & R2 ? 1.0f : 0.0f);
    if (remote && p.aim == Aim::IR && state.ir_valid && std::isfinite(state.ir_x) && std::isfinite(state.ir_y)) {
        const auto config = input_config(p);
        state.right_x = std::clamp(2 * state.ir_x / config.ir_width - 1, -1.0f, 1.0f);
        state.right_y = std::clamp(1 - 2 * state.ir_y / config.ir_height, -1.0f, 1.0f);
    } else if (remote && p.aim == Aim::MotionPlus && state.motion_plus_valid) {
        state.right_x = p.horizontal.read(state);
        state.right_y = p.vertical.read(state);
    }
    if (p.board && board.connected) {
        const float l = board.top_left + board.bottom_left, r = board.top_right + board.bottom_right;
        const float top = board.top_left + board.top_right, bottom = board.bottom_left + board.bottom_right;
        const float total = l + r;
        if (std::isfinite(total) && total > 0 && board.top_left >= 0 && board.top_right >= 0 &&
            board.bottom_left >= 0 && board.bottom_right >= 0) {
            state.left_x = (r - l) / total;
            state.left_y = (top - bottom) / total;
        }
    }
    return state;
}

} // namespace ps2wii::input
