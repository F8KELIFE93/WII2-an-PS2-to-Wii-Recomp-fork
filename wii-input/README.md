# Wii input bridge

This libogc module presents Wii hardware as a normalized PS2-style controller state. It is independent of the PS2 execution and graphics runtime, which the workbench does not yet provide.

## Build integration

Add `include/` to the include path and compile `src/input.cpp` with devkitPPC, devkitPPC's Wii rules, and libogc. Call `initialize(config)` once, then call `poll()` once per frame before reading `remote()`, `gamecube()`, or `balance_board()`.

The module reads Wii Remote buttons, Classic Controller sticks and analog shoulders, Nunchuk stick/buttons, IR pointer coordinates, MotionPlus raw gyro values, GameCube pads, and Wii Balance Board load/center values. Sticks and analog triggers are approximately `[-1, 1]` and `[0, 1]` respectively. IR coordinates are in the configured virtual-resolution pixels. Balance Board readings and MotionPlus gyro values are passed through in libogc's units; the game profile must calibrate or scale them.

## Accessory behavior

- **IR aiming:** enabled by default, using the requested virtual resolution (640×480 by default). The sensor bar must be available for pointer tracking.
- **MotionPlus:** opt in with `Config::enable_motion_plus`. Raw `rx/ry/rz` values are reported only when libogc identifies the active extension as MotionPlus. The bundled adapter uses libogc's current internal expansion value (`5`) because its public header does not name that value; define `PS2WII_MOTION_PLUS_EXPANSION_TYPE` when building against a revision that assigns a different value. libogc revisions differ in MotionPlus and pass-through expansion behavior; verify the exact library revision and hardware before relying on simultaneous MotionPlus plus Nunchuk input.
- **Balance Board:** read from the dedicated `WPAD_BALANCE_BOARD` channel. The four load readings are exposed without inventing units or a calibration profile.
- **Wii Zapper:** the shell has no separate electronic input identity. Set `wii_zapper_profile` to expose the Wiimote B trigger and IR aim fields as Zapper controls; the attached Nunchuk remains ordinary Wiimote expansion input when the selected libogc configuration supports it.
- **Classic Controller / GameCube controller:** expose the two analog sticks and map buttons into the common PS2 layout. GameCube ports are read through libogc's PAD API.

### PS2 button mapping

| PS2 action | Wii Remote / expansion | GameCube pad |
| --- | --- | --- |
| Cross / Circle | A / B | A / B |
| Square / Triangle | 1 / 2; Classic Y / X | X / Y |
| L1 / R1 | Nunchuk C / unavailable; Classic L / R | L / R trigger press |
| L2 / R2 | Nunchuk Z / unavailable; Classic ZL / ZR | L / R analog trigger |
| Start / Select | Plus / Minus | Start / Z |
| D-pad | Remote or Classic D-pad | D-pad |

This is a default translation, not a game-specific control patch. Games using pressure-sensitive PS2 face buttons, unusual analog ranges, or accessory-specific protocols need per-game input profiles.
