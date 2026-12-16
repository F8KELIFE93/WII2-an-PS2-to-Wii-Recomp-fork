# PS2 native runtime headers

This directory contains `runtime/include/ps2`, `runtime/src`, and `recomp`
sources from
[`exoteric33/ps2-native-recomp`](https://github.com/exoteric33/ps2-native-recomp),
upstream commit `cb5c2b671507423ec44ca6cdd18a3a70e9ee193f`. The upstream MIT
license is included in `LICENSE`. The source is vendored so the Wii runtime
build can be made reproducible without the separate reference checkout.

`runtime/include/ps2/vu.hpp` has two local portability changes: the non-x86
`tops` path and the exponent-difference clamp use scalar lane loops instead of
Clang-only vector built-ins. `runtime/include/ps2/vu_ops.hpp` also provides
GCC-compatible scalar lane fallbacks for vector min and reduce-or operations
that GCC 16.2.0 does not implement as Clang built-ins. These changes still need
differential checks against upstream and Wii gameplay before being treated as
validated runtime behavior.

The Wii build uses selected runtime sources and the local runner. It requires
`PS2WII_STRICT_AOT` in addition to `PS2WII_STATIC_ONLY`. The strict dispatch
paths stop when required native code is unavailable. The desktop interpreter,
WebGPU renderer and dynamic host compiler are excluded from this conversion
path. Upstream comments describe upstream experiments and do not establish
title support on Wii. See the [compatibility report](../../COMPATIBILITY.md)
for verified Wii results.
