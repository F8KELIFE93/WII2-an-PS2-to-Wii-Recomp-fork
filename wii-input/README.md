# Wii input bridge

The Wii runner uses this libogc module to send two normalized controller states to the PS2 pad service. All gameplay mappings are experimental. No physical accessory has passed an end-to-end gameplay check.

## Per-title controls

Add `--input-profile wii-input/profiles/SCUS-97472-ir.json` to the [staging command](../README.md#testing-a-generated-wii-diagnostic) to try the US diagnostic profile. Export previous results first. Staging compiles a UTF-8 JSON object into `CONTROLS.BIN`, checks its hash after writing and records it in the private staging manifest. The runner checks the boot argument again. A profile can change between runs without relinking the DOL.

Without a profile, port 1 uses Wii Remote channel 0 with its connected expansion. Port 2 uses GameCube port 0. Both use traditional sticks. The table describes the available JSON settings.

| Field | Accepted values and behavior |
| --- | --- |
| `boot` | Required. Match the boot argument in the private `boot.txt`, including case and any version suffix. Escape a backslash as `\\` in JSON. |
| `primary` | `remote`, `gamecube` or `auto` (default in a profile). Auto gives the Remote priority when connected. The other controller goes to port 2. A connection change can swap the ports. |
| `buttons` | Optional object mapping normalized button names to replacements or `off` for port 1. Unlisted inputs retain their assignments. |
| `aim` | `stick` (default), `ir` or `motion_plus`. A valid Remote sample drives the right stick. An unavailable sample falls back to the physical stick. |
| `zapper_trigger` | `off` (default) or a normalized destination button. The Remote B trigger replaces its usual Circle action. |
| `balance_board` | `off` (default) or `left_stick`. A connected primary controller is required. The difference in opposing corner loads divided by total load drives each axis. Zero or invalid load preserves the stick. |
| `gyro` | Required only for MotionPlus. Supply `horizontal` and `vertical` objects, each with `axis` (`x`, `y` or `z`), `center` and nonzero `span`. Use distinct axes and signed 16-bit calibration values. |

Valid button names are `cross`, `circle`, `square`, `triangle`, `l1`, `r1`, `l2`, `r2`, `start`, `select`, `l3`, `r3`, `up`, `down`, `left` and `right`. For example, `"buttons": {"square": "cross", "cross": "square"}` swaps two face buttons. The runner applies each binding once.

## Build integration

Add `include/` to the include path and compile `src/input.cpp` with devkitPPC, devkitPPC's Wii rules, and libogc. Call `initialize(config)` once, then call `poll()` once per frame before reading `remote()`, `gamecube()`, or `balance_board()`.

The module reads Wii Remote buttons, Classic Controller sticks and analog shoulders, Nunchuk stick/buttons, IR pointer coordinates, MotionPlus raw gyro values, GameCube pads, and Wii Balance Board load/center values. Sticks and analog triggers are approximately `[-1, 1]` and `[0, 1]` respectively. IR coordinates are in the configured virtual-resolution pixels. Balance Board readings and MotionPlus gyro values are passed through in libogc's units; the game profile must calibrate or scale them.

## Accessory behavior

- **IR aiming** maps the center of the 640×480 virtual area to a neutral stick. Moving toward an edge increases deflection. Absolute aiming in a game's world needs title-specific verification.
- **MotionPlus** scales raw angular samples using `(raw - center) / span` and clamps to the stick range. Measure the neutral reading and full deflection on the intended hardware. A negative span reverses the axis. The installed wiiuse headers define `EXP_MOTION_PLUS`. Simultaneous gyro and Nunchuk pass-through remain unverified.
- **Balance Board** uses the dedicated `WPAD_BALANCE_BOARD` channel.
- **Wii Zapper** uses the Remote trigger and optional IR. The shell has no separate electronic identity.
- **Nunchuk and Classic Controller** reuse two button bits. The expansion type distinguishes C and Z from Classic Left and Up. The Wii build checks this mapping against the installed headers.

### PS2 button mapping

| PS2 action | Wii Remote / expansion | GameCube pad |
| --- | --- | --- |
| Cross / Circle | A / B | A / B |
| Square / Triangle | 1 / 2; Classic Y / X | X / Y |
| L1 / R1 | Nunchuk C / unavailable; Classic L / R | L / R trigger press |
| L2 / R2 | Nunchuk Z / unavailable; Classic ZL / ZR | L / R analog trigger |
| Start / Select | Plus / Minus | Start / Z |
| D-pad | Remote or Classic D-pad | D-pad |

The runner records profile selection and observed signal types in `input_profile`. A loaded profile and a connected controller are separate observations. Actual in-game actions still need testing.
