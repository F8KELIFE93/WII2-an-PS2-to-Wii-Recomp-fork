#include "ps2wii/activity.hpp"
#include <cassert>
#include <string>

static std::string captured;

int main() {
    ps2wii::Activity activity;
    activity.code_load(1024);
    activity.code_load(2048);
    activity.disc_read(128, 0, 0);
    activity.disc_read(4096, 2048, 2048);
    activity.disc_read(1ull << 32, 1024, 3);
    activity.report(16, 42, [](const char *line) { captured = line; });
    assert(captured == "activity frame=16 dispatch=42 loads=2 code_bytes=3072 reads=2 "
                       "disc_bytes=2051 short=1 last_offset=4294967296");
    for (unsigned i = 0; i < 4096; ++i) {
        activity.code_load(1u << 20);
        activity.disc_read(0, 1u << 20, 1u << 20);
    }
    activity.report(32, 100, [](const char *line) { captured = line; });
    assert(captured == "activity frame=32 dispatch=100 loads=4098 code_bytes=4294970368 reads=4098 "
                       "disc_bytes=4294969347 short=1 last_offset=0");
}
