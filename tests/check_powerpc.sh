#!/usr/bin/env bash
# Ubuntu 24.04 packages: g++-powerpc-linux-gnu and qemu-user.
set -euo pipefail
cd "$(dirname "$0")/.."
runtime=third_party/ps2-native-recomp/runtime
scratch=$(mktemp -d)
trap 'rm -f "$scratch/dma_vif"; rmdir "$scratch"' EXIT
powerpc-linux-gnu-g++ -std=c++20 -O1 -static -UNDEBUG -DPS2WII_WII=1 \
    -ffunction-sections -fdata-sections -Wl,--gc-sections \
    -I "$runtime/include" -I "$runtime/src" \
    tests/fixtures/dma_vif.cpp "$runtime/src/vif.cpp" -latomic -o "$scratch/dma_vif"
qemu-ppc "$scratch/dma_vif"
echo "Passed big-endian DMA tag, VIF UNPACK, split stream, MPG and DIRECT checks"
