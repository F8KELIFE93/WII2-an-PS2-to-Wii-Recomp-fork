#pragma once

#include <cstdint>

namespace ps2wii {
namespace input {

enum Button : std::uint32_t {
    Cross    = 1u << 0,
    Circle   = 1u << 1,
    Square   = 1u << 2,
    Triangle = 1u << 3,
    L1       = 1u << 4,
    R1       = 1u << 5,
    L2       = 1u << 6,
    R2       = 1u << 7,
    Start    = 1u << 8,
    Select   = 1u << 9,
    L3       = 1u << 10,
    R3       = 1u << 11,
    DpadUp   = 1u << 12,
    DpadDown = 1u << 13,
    DpadLeft = 1u << 14,
    DpadRight= 1u << 15,
};

struct ControllerState {
    bool connected = false;
    std::uint32_t buttons = 0;
    float left_x = 0.0f;
    float left_y = 0.0f;
    float right_x = 0.0f;
    float right_y = 0.0f;
    float l2_analog = 0.0f;
    float r2_analog = 0.0f;
    bool ir_valid = false;
    float ir_x = 0.0f;
    float ir_y = 0.0f;
    bool motion_plus_valid = false;
    std::int16_t gyro_x = 0;
    std::int16_t gyro_y = 0;
    std::int16_t gyro_z = 0;
    bool zapper_trigger = false;
};

struct BalanceBoardState {
    bool connected = false;
    // The four interpolated readings and center coordinates from libogc.
    // Their units and calibration are left to the game profile.
    float top_left = 0.0f;
    float top_right = 0.0f;
    float bottom_left = 0.0f;
    float bottom_right = 0.0f;
    float center_x = 0.0f;
    float center_y = 0.0f;
};

struct Config {
    bool enable_ir = true;
    bool enable_motion_plus = false;
    bool wii_zapper_profile = false;
    std::uint16_t ir_width = 640;
    std::uint16_t ir_height = 480;
};

// Initialize libogc's Wiimote and GameCube controller input systems.
bool initialize(const Config& config);

// Call exactly once per game frame before reading any states.
void poll();

// Wiimote channels are numbered 0 through 3.
const ControllerState& remote(unsigned channel);

// GameCube controller ports are numbered 0 through 3.
const ControllerState& gamecube(unsigned port);

// The Wii Balance Board is exposed by libogc on WPAD_BALANCE_BOARD.
const BalanceBoardState& balance_board();

} // namespace input
} // namespace ps2wii
