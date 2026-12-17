#include "ps2wii/controls.hpp"

#include <cassert>

using namespace ps2wii::input;

int main() {
    // The same signed calibration packet as test_input_profile.py.
    std::uint8_t data[] = {
        'P','2','C','1', 1,2,5,1, 2,0x20,0,0xfe,0, 0,0xff,0xff,1,0,
        7,16,2,3,4,5,6,7,8,9,10,11,12,13,14,15,'X'
    };
    Controls p;
    assert(!decode_controls(data, sizeof data - 1, "X", p));
    assert(!decode_controls(data, sizeof data, "Y", p));
    assert(decode_controls(data, sizeof data, "X", p));
    assert(input_config(p).enable_motion_plus && !input_config(p).enable_ir);
    assert(p.horizontal.center == 8192 && p.horizontal.span == -512);
    assert(p.vertical.center == -1 && p.vertical.span == 256);
    ControllerState remote;
    remote.connected = true;
    remote.motion_plus_valid = true;
    remote.gyro_z = 8448;
    remote.gyro_x = 511;
    remote.buttons = Cross | Circle;
    remote.zapper_trigger = true;
    BalanceBoardState board;
    board.connected = true;
    board.bottom_left = 1;
    board.bottom_right = 3;
    auto pad = map_primary(p, remote, true, board);
    assert(pad.buttons == (R1 | R2) && pad.r2_analog == 1);
    assert(pad.right_x == -0.5f && pad.right_y == 1);
    assert(pad.left_x == 0.5f && pad.left_y == -1);

    data[11] = 0;
    assert(!decode_controls(data, sizeof data, "X", p));
    data[11] = 0xfe;
    data[20] = 99;
    assert(!decode_controls(data, sizeof data, "X", p));
    p = {};
    p.primary = Primary::Auto;
    p.aim = Aim::IR;
    remote.right_x = -0.5f;
    remote.right_y = 0.25f;
    remote.ir_valid = true;
    remote.ir_x = input_config(p).ir_width;
    remote.ir_y = 0;
    assert(primary_is_remote(p, remote));
    pad = map_primary(p, remote, true, {});
    assert(pad.right_x == 1 && pad.right_y == 1);
    remote.ir_valid = false;
    pad = map_primary(p, remote, true, {});
    assert(pad.right_x == -0.5f && pad.right_y == 0.25f);
    remote.connected = false;
    assert(!primary_is_remote(p, remote));
    assert(map_primary(p, remote, true, board).buttons == 0);
    ControllerState cube;
    cube.connected = true;
    cube.buttons = L2;
    cube.l2_analog = 0.75f;
    cube.right_x = 0.25f;
    pad = map_primary(p, cube, false, {});
    assert(pad.buttons == L2 && pad.l2_analog == 0.75f && pad.right_x == 0.25f);
}
