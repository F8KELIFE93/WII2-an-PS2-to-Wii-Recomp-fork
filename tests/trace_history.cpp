#include "ps2wii/trace_history.hpp"
#include <cassert>
#include <string>
#include <vector>

int main() {
    using Lines = std::vector<std::string>;
    ps2wii::TraceHistory<3, 2> trace;
    auto read = [&] {
        Lines lines;
        trace.visit([&](const char *line) { lines.emplace_back(line); });
        return lines;
    };
    assert(trace.empty() && read().empty());
    trace.append("boot");
    trace.append("activity frame=16");
    assert(!trace.empty() && read() == Lines({"boot", "activity frame=16"}));
    trace.append("ee_thread frame=16");
    trace.append("activity frame=32");
    assert(read() == Lines({"activity frame=16", "ee_thread frame=16", "activity frame=32"}));
    trace.append("other");
    assert(read() == Lines({"activity frame=16", "ee_thread frame=16", "activity frame=32", "other"}));
    trace.append("activity frame=48");
    trace.append("activity frame=64");
    trace.append("new");
    trace.append("latest");
    assert(read() == Lines({"activity frame=16", "activity frame=32", "activity frame=64", "new", "latest"}));
    trace.append(std::string(300, 'x').c_str());
    assert(read() == Lines({"activity frame=16", "activity frame=32", "new", "latest", std::string(255, 'x')}));
}
