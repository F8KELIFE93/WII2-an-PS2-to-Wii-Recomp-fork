#include "ps2wii/input.hpp"

#include <gccore.h>
#include <ogc/pad.h>
#include <wiiuse/wpad.h>

#include <cmath>

namespace ps2wii {
namespace input {
namespace {

constexpr unsigned kControllerCount = 4;
#ifndef PS2WII_MOTION_PLUS_EXPANSION_TYPE
#define PS2WII_MOTION_PLUS_EXPANSION_TYPE EXP_MOTION_PLUS
#endif
constexpr int kMotionPlusType = PS2WII_MOTION_PLUS_EXPANSION_TYPE;
constexpr float kPi = 3.14159265358979323846f;

Config g_config{};
bool g_initialized = false;
bool g_remote_configured[kControllerCount]{};
ControllerState g_remotes[kControllerCount]{};
ControllerState g_gamecube[kControllerCount]{};
BalanceBoardState g_balance_board{};

constexpr void set_button(ControllerState& state, std::uint32_t source, std::uint32_t mask, Button target) {
    if ((source & mask) != 0) state.buttons |= static_cast<std::uint32_t>(target);
}

float stick_x(const joystick_t& stick) {
    const float angle = stick.ang * (kPi / 180.0f);
    return stick.mag * std::sin(angle);
}

float stick_y(const joystick_t& stick) {
    const float angle = stick.ang * (kPi / 180.0f);
    return stick.mag * std::cos(angle);
}

void configure_remote(unsigned channel) {
    const s32 format = g_config.enable_ir ? WPAD_FMT_BTNS_ACC_IR : WPAD_FMT_BTNS_ACC;
    WPAD_SetDataFormat(static_cast<s32>(channel), format);
    if (g_config.enable_ir) {
        WPAD_SetVRes(static_cast<s32>(channel), g_config.ir_width, g_config.ir_height);
    }
    if (g_config.enable_motion_plus) {
        // MotionPlus is a Wiimote-side mode. A pass-through Nunchuk may not be
        // exposed at the same time by every libogc/wiiuse revision.
        WPAD_SetMotionPlus(static_cast<s32>(channel), 1);
    }
    g_remote_configured[channel] = true;
}

constexpr void map_remote_buttons(ControllerState& state, std::uint32_t held, int expansion) {
    // Nunchuk Z and C reuse the Classic Up and Left bits in libogc.
    if (expansion == WPAD_EXP_NUNCHUK) {
        set_button(state, held, WPAD_NUNCHUK_BUTTON_C, L1);
        set_button(state, held, WPAD_NUNCHUK_BUTTON_Z, L2);
        if (held & WPAD_NUNCHUK_BUTTON_Z) state.l2_analog = 1.0f;
    }
    if (expansion != WPAD_EXP_CLASSIC) held &= 0xffffu;
    set_button(state, held, WPAD_BUTTON_A | WPAD_CLASSIC_BUTTON_A, Cross);
    set_button(state, held, WPAD_BUTTON_B | WPAD_CLASSIC_BUTTON_B, Circle);
    set_button(state, held, WPAD_BUTTON_1 | WPAD_CLASSIC_BUTTON_Y, Square);
    set_button(state, held, WPAD_BUTTON_2 | WPAD_CLASSIC_BUTTON_X, Triangle);
    set_button(state, held, WPAD_CLASSIC_BUTTON_FULL_L, L1);
    set_button(state, held, WPAD_CLASSIC_BUTTON_ZL, L2);
    set_button(state, held, WPAD_CLASSIC_BUTTON_FULL_R, R1);
    set_button(state, held, WPAD_CLASSIC_BUTTON_ZR, R2);
    set_button(state, held, WPAD_BUTTON_PLUS | WPAD_CLASSIC_BUTTON_PLUS, Start);
    set_button(state, held, WPAD_BUTTON_MINUS | WPAD_CLASSIC_BUTTON_MINUS, Select);
    set_button(state, held, WPAD_CLASSIC_BUTTON_UP | WPAD_BUTTON_UP, DpadUp);
    set_button(state, held, WPAD_CLASSIC_BUTTON_DOWN | WPAD_BUTTON_DOWN, DpadDown);
    set_button(state, held, WPAD_CLASSIC_BUTTON_LEFT | WPAD_BUTTON_LEFT, DpadLeft);
    set_button(state, held, WPAD_CLASSIC_BUTTON_RIGHT | WPAD_BUTTON_RIGHT, DpadRight);
}

// Check the shared expansion bits against the SDK used for the Wii build.
static_assert([] {
    ControllerState nunchuk{}, classic{}, other{};
    map_remote_buttons(nunchuk, WPAD_BUTTON_A | WPAD_NUNCHUK_BUTTON_C | WPAD_NUNCHUK_BUTTON_Z, WPAD_EXP_NUNCHUK);
    map_remote_buttons(classic, WPAD_CLASSIC_BUTTON_UP | WPAD_CLASSIC_BUTTON_LEFT, WPAD_EXP_CLASSIC);
    map_remote_buttons(other, WPAD_NUNCHUK_BUTTON_Z, WPAD_EXP_NONE);
    return nunchuk.buttons == (Cross | L1 | L2) && nunchuk.l2_analog == 1.0f &&
           classic.buttons == (DpadUp | DpadLeft) && other.buttons == 0;
}());

void read_remote(unsigned channel) {
    ControllerState state{};
    u32 device_type = 0;
    const s32 probe = WPAD_Probe(static_cast<s32>(channel), &device_type);
    if (probe != WPAD_ERR_NONE) {
        g_remotes[channel] = state;
        g_remote_configured[channel] = false;
        return;
    }

    state.connected = true;
    if (!g_remote_configured[channel]) configure_remote(channel);

    const WPADData* data = WPAD_Data(static_cast<s32>(channel));
    if (data == nullptr || data->err != WPAD_ERR_NONE) {
        g_remotes[channel] = state;
        return;
    }

    const std::uint32_t held = WPAD_ButtonsHeld(static_cast<s32>(channel));
    map_remote_buttons(state, held, data->exp.type);

    if (data->exp.type == WPAD_EXP_CLASSIC) {
        state.left_x = stick_x(data->exp.classic.ljs);
        state.left_y = stick_y(data->exp.classic.ljs);
        state.right_x = stick_x(data->exp.classic.rjs);
        state.right_y = stick_y(data->exp.classic.rjs);
        state.l2_analog = data->exp.classic.l_shoulder;
        state.r2_analog = data->exp.classic.r_shoulder;
    } else if (data->exp.type == WPAD_EXP_NUNCHUK) {
        state.left_x = stick_x(data->exp.nunchuk.js);
        state.left_y = stick_y(data->exp.nunchuk.js);
    }

    if (g_config.enable_ir && data->ir.valid) {
        state.ir_valid = true;
        state.ir_x = data->ir.x;
        state.ir_y = data->ir.y;
    }

    // Read the expansion union only when wiiuse identifies a gyro.
    if (g_config.enable_motion_plus && data->exp.type == kMotionPlusType) {
        state.motion_plus_valid = true;
        state.gyro_x = data->exp.mp.rx;
        state.gyro_y = data->exp.mp.ry;
        state.gyro_z = data->exp.mp.rz;
    }

    state.zapper_trigger = g_config.wii_zapper_profile && (held & WPAD_BUTTON_B) != 0;
    g_remotes[channel] = state;
}

void map_gamecube_buttons(ControllerState& state, u16 held) {
    set_button(state, held, PAD_BUTTON_A, Cross);
    set_button(state, held, PAD_BUTTON_B, Circle);
    set_button(state, held, PAD_BUTTON_X, Square);
    set_button(state, held, PAD_BUTTON_Y, Triangle);
    set_button(state, held, PAD_TRIGGER_L, L1);
    set_button(state, held, PAD_TRIGGER_R, R1);
    set_button(state, held, PAD_TRIGGER_Z, Select);
    set_button(state, held, PAD_BUTTON_START, Start);
    set_button(state, held, PAD_BUTTON_UP, DpadUp);
    set_button(state, held, PAD_BUTTON_DOWN, DpadDown);
    set_button(state, held, PAD_BUTTON_LEFT, DpadLeft);
    set_button(state, held, PAD_BUTTON_RIGHT, DpadRight);
}

void read_gamecube(unsigned port, const PADStatus& pad) {
    ControllerState state{};
    if (pad.err == PAD_ERR_NONE) {
        state.connected = true;
        map_gamecube_buttons(state, pad.button);
        state.left_x = static_cast<float>(pad.stickX) / 127.0f;
        state.left_y = static_cast<float>(pad.stickY) / 127.0f;
        state.right_x = static_cast<float>(pad.substickX) / 127.0f;
        state.right_y = static_cast<float>(pad.substickY) / 127.0f;
        state.l2_analog = static_cast<float>(pad.triggerL) / 255.0f;
        state.r2_analog = static_cast<float>(pad.triggerR) / 255.0f;
        if (state.l2_analog >= 0.5f) state.buttons |= static_cast<std::uint32_t>(L2);
        if (state.r2_analog >= 0.5f) state.buttons |= static_cast<std::uint32_t>(R2);
    }
    g_gamecube[port] = state;
}

void read_balance_board() {
    BalanceBoardState state{};
    u32 device_type = 0;
    if (WPAD_Probe(WPAD_BALANCE_BOARD, &device_type) != WPAD_ERR_NONE) {
        g_balance_board = state;
        return;
    }

    const WPADData* data = WPAD_Data(WPAD_BALANCE_BOARD);
    if (data != nullptr && data->err == WPAD_ERR_NONE &&
        data->exp.type == WPAD_EXP_WIIBOARD) {
        state.connected = true;
        state.top_left = data->exp.wb.tl;
        state.top_right = data->exp.wb.tr;
        state.bottom_left = data->exp.wb.bl;
        state.bottom_right = data->exp.wb.br;
        state.center_x = data->exp.wb.x;
        state.center_y = data->exp.wb.y;
    }
    g_balance_board = state;
}

} // namespace

bool initialize(const Config& config) {
    if (config.enable_ir && (config.ir_width == 0 || config.ir_height == 0)) return false;
    g_config = config;
    if (WPAD_Init() != WPAD_ERR_NONE) return false;
    PAD_Init();
    g_initialized = true;
    return true;
}

void poll() {
    if (!g_initialized) return;
    WPAD_ScanPads();
    PAD_ScanPads();
    PADStatus pads[PAD_CHANMAX]{};
    PAD_Read(pads);
    for (unsigned channel = 0; channel < kControllerCount; ++channel) {
        read_remote(channel);
        read_gamecube(channel, pads[channel]);
    }
    read_balance_board();
}

const ControllerState& remote(unsigned channel) {
    static const ControllerState empty{};
    return channel < kControllerCount ? g_remotes[channel] : empty;
}

const ControllerState& gamecube(unsigned port) {
    static const ControllerState empty{};
    return port < kControllerCount ? g_gamecube[port] : empty;
}

const BalanceBoardState& balance_board() {
    return g_balance_board;
}

} // namespace input
} // namespace ps2wii
