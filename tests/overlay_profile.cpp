#include "ps2wii/overlay_profile.hpp"
#include <array>
#include <cassert>
#include <string>

int main() {
    ps2wii::OverlayProfile profile;
    int a = -1, b = -1, c = -1;
    profile.touch(91, a, true);
    profile.touch(13, b, true);
    profile.touch(15, c, true);
    profile.touch(13, b, false);
    profile.touch(91, a, false);
    profile.touch(15, c, true);
    profile.write(stdout);

    ps2wii::OverlayProfile full;
    std::array<int, 129> slots;
    slots.fill(-1);
    for (unsigned i = 0; i < slots.size(); ++i)
        full.touch(i + 100, slots[i], true);
    full.touch(226, slots[126], false);
    full.touch(100, slots[0], false);
    auto *file = std::tmpfile();
    if (!file) return 1;
    full.write(file);
    std::rewind(file);
    char row[128];
    std::string report;
    while (std::fgets(row, sizeof row, file)) report += row;
    std::fclose(file);
    assert(report.find("overlay_profile_truncated\n") != std::string::npos);
    assert(report.find("overlay_pair 226 227 1\n") != std::string::npos);
    assert(report.find("overlay_pair 100 101 1\n") != std::string::npos);
    assert(report.find("overlay_pair 100 227 1\n") != std::string::npos);
}
