#include "ps2wii/vu_recording.hpp"
#include <cassert>
#include <string_view>

int main() {
    using ps2wii::vu_recording_directory;
    using namespace std::string_view_literals;
    assert(vu_recording_directory("1234567890ABCDEF_0010.bin", 16384) == "vu1-recordings/"sv);
    assert(vu_recording_directory("1234567890abcdef_0ff8.bin", 4096) == "vu0-recordings/"sv);
    assert(vu_recording_directory("0000000000000000_3FF8.bin", 16384) == "vu1-recordings/"sv);
    assert(vu_recording_directory("0000000000000000_0000.bin", 4096) == "vu0-recordings/"sv);
    assert(!vu_recording_directory("1234567890ABCDEF_1000.bin", 4096));
    assert(!vu_recording_directory("1234567890ABCDEF_0000.bin", 8192));
    for (auto name : {"1234567890ABCDEF_4000.bin", "1234567890ABCDEF_0011.bin",
                      "1234567890ABCDEF_000X.bin", "1234567890ABCDEF_000_.bin",
                      "12345.7890ABCDEF_0010.bin", "1234567890ABCDEF_0010.bin/",
                      "1234567890ABCDEF_0010.exe", "../4567890ABCDEF_0010.bin",
                      "1234567890ABCDEF_0010", "1234567890ABCDEF-0010.bin", ""})
        assert(!vu_recording_directory(name, 16384));
}
