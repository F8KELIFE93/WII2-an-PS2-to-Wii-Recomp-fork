// Link the strict translator's output to the CPU and table declarations
// from Samir Nuri and the ps2-native-recomp contributors. Only registration
// is stubbed. The instructions themselves come from tools/ioprecomp.
#include "iop/iop.hpp"
#include <cassert>

bool register_generated_iop();

namespace ps2::iop {
static const NativeInstructionEntry *table;

bool register_native_instructions(const NativeInstructionEntry *entries, std::size_t count) {
    assert(count == 5 && entries);
    table = entries;
    for (unsigned i = 0; i < count; ++i)
        assert(table[i].pc == 0x1000 + i * 4 && table[i].execute);
    assert(table[0].word == 0x10200002 && table[1].word == 0x2402fffd);
    return true;
}
}  // namespace ps2::iop

int main() {
    using namespace ps2::iop;
    assert(register_generated_iop() && table);
    for (const bool taken : {true, false}) {
        Cpu cpu{};
        cpu.pc = 0x1000;
        cpu.npc = 0x1004;
        cpu.r[1] = taken ? 0 : 1;
        cpu.r[31] = 0x2000;
        std::int64_t budget = taken ? 4 : 5;
        const auto step = [&](unsigned index) {
            assert(cpu.pc == table[index].pc);
            const auto before = budget;
            table[index].execute(cpu, budget);
            assert(budget == before - 1 && cpu.r[0] == 0);
        };
        step(0);  // branch
        assert(cpu.npc == (taken ? 0x100cu : 0x1008u));
        step(1);  // signed immediate in the delay slot on either path
        assert(cpu.r[2] == 0xfffffffdu);
        if (!taken) step(2);
        assert(cpu.r[2] == (taken ? 0xfffffffdu : 4u));
        step(3);  // JR must execute its delay slot before returning
        assert(cpu.npc == 0x2000);
        step(4);  // attempt to overwrite the zero register
        assert(cpu.pc == 0x2000 && cpu.npc == 0x2004 && budget == 0);
    }
}
