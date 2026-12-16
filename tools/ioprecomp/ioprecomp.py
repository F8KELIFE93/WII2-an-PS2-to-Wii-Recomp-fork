#!/usr/bin/env python3
"""Translate captured IOP R3000 instruction paths into Wii-buildable C++.

Snapshots use the PS2WIOP1 header written by the strict Wii runner. Each
generated function implements one fixed guest instruction; runtime dispatch
checks the captured word before entering the compiled PowerPC function.
"""

from __future__ import annotations

import argparse
from collections import deque
from dataclasses import dataclass
import json
from pathlib import Path
import struct
import sys


MAGIC = b"PS2WIOP1"
RAM_BYTES = 2 << 20
MASK = RAM_BYTES - 1
CHUNK_INSTRUCTIONS = 512
DEFAULT_MAX_INSTRUCTIONS = 131_072
MAX_TABLE_INSTRUCTIONS = RAM_BYTES // 4


class ConversionError(Exception):
    pass


def key(address: int) -> int:
    physical = address & 0x1FFFFFFF
    if address & 3:
        raise ConversionError(f"unaligned IOP instruction address 0x{address:08X}")
    if physical >= 0x00800000:
        raise ConversionError(f"IOP instruction address 0x{address:08X} is outside RAM (physical 0x{physical:08X})")
    return physical & MASK


def signed16(word: int) -> int:
    value = word & 0xFFFF
    return value - 0x10000 if value & 0x8000 else value


def parse_address(text: str) -> int:
    try:
        return int(text, 0)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid IOP address: {text}") from exc


def parse_instruction_limit(text: str) -> int:
    try:
        value = int(text, 0)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid instruction limit: {text}") from exc
    if not 1 <= value <= MAX_TABLE_INSTRUCTIONS:
        raise argparse.ArgumentTypeError(f"instruction limit must be between 1 and {MAX_TABLE_INSTRUCTIONS}")
    return value


@dataclass
class Snapshot:
    path: Path
    entry: int
    ram: bytes

    @classmethod
    def read(cls, path: Path) -> "Snapshot":
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise ConversionError(f"cannot read snapshot {path}: {exc}") from exc
        if len(data) != 20 + RAM_BYTES or data[:8] != MAGIC:
            raise ConversionError(f"{path}: expected PS2WIOP1 header and exactly {RAM_BYTES} RAM bytes")
        version, entry, size = struct.unpack_from("<III", data, 8)
        if version != 1 or size != RAM_BYTES:
            raise ConversionError(f"{path}: unsupported snapshot version or RAM size")
        return cls(path, entry, data[20:])

    def word(self, address: int) -> int:
        return struct.unpack_from("<I", self.ram, key(address))[0]


def instruction_kind(word: int) -> str:
    op = word >> 26
    rs, rt, rd = (word >> 21) & 31, (word >> 16) & 31, (word >> 11) & 31
    if op == 0:
        funct = word & 63
        if funct in (0, 2, 3, 4, 6, 7, 8, 9, 12, 13, 16, 17, 18, 19, 24, 25, 26, 27, 32, 33, 34, 35, 36, 37, 38, 39, 42, 43):
            return "special"
        raise ConversionError(f"unsupported R3000 SPECIAL function {funct:#04x}")
    if op == 1:
        if rt not in (0, 1, 16, 17):
            raise ConversionError(f"unsupported REGIMM variant rt={rt} in instruction {word:08X}")
        return "regimm"
    if op in (2, 3):
        return "jump"
    if op in (4, 5, 6, 7):
        return "branch"
    if op in (8, 9):
        return "nop" if rt == 0 else "addiu"
    if op in (10, 11, 12, 13, 14, 15):
        return "nop" if rt == 0 else "immediate"
    if op == 16:
        rs = (word >> 21) & 31
        rd = (word >> 11) & 31
        if rs == 0 and rd in (12, 13, 14, 15):
            return "cop0"  # MFC0 for status, cause, EPC, and PRID.
        if rs == 4 and rd in (12, 13, 14):
            return "cop0"  # MTC0 for status, cause, and EPC.
        if word == 0x42000010:
            return "cop0"  # RFE.
        raise ConversionError(f"unsupported COP0 instruction {word:08X}")
    if op in (32, 33, 34, 35, 36, 37, 38, 40, 41, 42, 43, 46):
        return "memory"
    if op == 47:
        return "nop"  # CACHE is a no-op in the existing IOP runtime.
    if op == 63:
        return "hle"  # Runtime-generated service stubs; handled directly by the strict dispatcher.
    raise ConversionError(f"unsupported R3000 primary opcode {op:#04x}")


def transfer_states(pc: int, npc: int, word: int) -> tuple[list[tuple[int, int]], bool]:
    """Return statically known (pc,npc) successors and whether the op is HLE."""
    op, next_pc = word >> 26, npc
    after = (npc + 4) & 0xFFFFFFFF
    kind = instruction_kind(word)
    if kind == "hle":
        return [], True
    if kind == "jump":
        target = ((pc & 0xF0000000) | ((word & 0x03FFFFFF) << 2)) & 0xFFFFFFFF
        successors = [(key(next_pc), key(target))]
        if op == 3:  # JAL returns to PC+8 after its delay slot.
            ret = (pc + 8) & 0xFFFFFFFF
            successors.append((key(ret), key(ret + 4)))
        return successors, False
    if kind in ("branch", "regimm"):
        target = (pc + 4 + (signed16(word) << 2)) & 0xFFFFFFFF
        successors = [(key(next_pc), key(target)), (key(next_pc), key(after))]
        if kind == "regimm" and ((word >> 16) & 31) & 0x10:
            ret = (pc + 8) & 0xFFFFFFFF
            successors.append((key(ret), key(ret + 4)))
        return successors, False
    if kind == "special" and (word & 63) in (8, 9):  # JR/JALR: scan the delay word; dynamic target fails closed at runtime.
        successors = [(key(next_pc), key(next_pc + 4))]
        if (word & 63) == 9:
            ret = (pc + 8) & 0xFFFFFFFF
            successors.append((key(ret), key(ret + 4)))
        return successors, False
    return [(key(next_pc), key(after))], False


def emit_instruction(name: str, address: int, word: int) -> str:
    op = word >> 26
    rs, rt, rd = (word >> 21) & 31, (word >> 16) & 31, (word >> 11) & 31
    sa, funct, imm = (word >> 6) & 31, word & 63, signed16(word)
    lines = [
        f"void {name}(ps2::iop::Cpu &c, std::int64_t &budget) {{",
        "    if (budget-- <= 0) return;",
        "    auto &r = c.r;",
        "    const std::uint32_t pc = c.pc;",
        "    const std::uint32_t next = c.npc;",
        "    std::uint32_t after = next + 4u;",
    ]
    def add(text: str) -> None:
        lines.append("    " + text)

    if op == 0:
        if rd == 0 and funct in (0, 2, 3, 4, 6, 7, 16, 18, 32, 33, 34, 35, 36, 37, 38, 39, 42, 43):
            pass  # Matches the runtime's decode-to-NOP optimization.
        elif funct == 0: add(f"r[{rd}] = r[{rt}] << {sa}u;")
        elif funct == 2: add(f"r[{rd}] = r[{rt}] >> {sa}u;")
        elif funct == 3: add(f"r[{rd}] = static_cast<std::uint32_t>(static_cast<std::int32_t>(r[{rt}]) >> {sa}u);")
        elif funct == 4: add(f"r[{rd}] = r[{rt}] << (r[{rs}] & 31u);")
        elif funct == 6: add(f"r[{rd}] = r[{rt}] >> (r[{rs}] & 31u);")
        elif funct == 7: add(f"r[{rd}] = static_cast<std::uint32_t>(static_cast<std::int32_t>(r[{rt}]) >> (r[{rs}] & 31u));")
        elif funct == 8: add(f"after = r[{rs}];")
        elif funct == 9:
            add(f"const std::uint32_t target = r[{rs}];")
            add(f"r[{rd}] = pc + 8u;")
            add("after = target;")
        elif funct == 12:
            add("c.pc = next; c.npc = after; r[0] = 0;")
            add("ps2::iop::kernel::syscall(c, pc);")
            add("r[0] = 0; return;")
        elif funct == 13: add(f"std::fprintf(stderr, \"[iop] break at 0x%08X\\n\", pc);")
        elif funct == 16: add(f"r[{rd}] = c.hi;")
        elif funct == 17: add(f"c.hi = r[{rs}];")
        elif funct == 18: add(f"r[{rd}] = c.lo;")
        elif funct == 19: add(f"c.lo = r[{rs}];")
        elif funct in (24, 25):
            if funct == 24:
                add(f"const std::int64_t product = static_cast<std::int64_t>(static_cast<std::int32_t>(r[{rs}])) * static_cast<std::int32_t>(r[{rt}]);")
            else:
                add(f"const std::uint64_t product = static_cast<std::uint64_t>(r[{rs}]) * r[{rt}];")
            add("c.lo = static_cast<std::uint32_t>(product);")
            add("c.hi = static_cast<std::uint32_t>(static_cast<std::uint64_t>(product) >> 32);")
        elif funct in (26, 27):
            if funct == 26:
                add(f"const std::int32_t n = static_cast<std::int32_t>(r[{rs}]), d = static_cast<std::int32_t>(r[{rt}]);")
                add("if (d == 0) { c.lo = n < 0 ? 1u : 0xFFFFFFFFu; c.hi = static_cast<std::uint32_t>(n); }")
                add("else if (n == INT32_MIN && d == -1) { c.lo = static_cast<std::uint32_t>(INT32_MIN); c.hi = 0; }")
                add("else { c.lo = static_cast<std::uint32_t>(n / d); c.hi = static_cast<std::uint32_t>(n % d); }")
            else:
                add(f"const std::uint32_t n = r[{rs}], d = r[{rt}];")
                add("if (d == 0) { c.lo = 0xFFFFFFFFu; c.hi = n; }")
                add("else { c.lo = n / d; c.hi = n % d; }")
        elif funct in (32, 33): add(f"r[{rd}] = r[{rs}] + r[{rt}];")
        elif funct in (34, 35): add(f"r[{rd}] = r[{rs}] - r[{rt}];")
        elif funct == 36: add(f"r[{rd}] = r[{rs}] & r[{rt}];")
        elif funct == 37: add(f"r[{rd}] = r[{rs}] | r[{rt}];")
        elif funct == 38: add(f"r[{rd}] = r[{rs}] ^ r[{rt}];")
        elif funct == 39: add(f"r[{rd}] = ~(r[{rs}] | r[{rt}]);")
        elif funct == 42: add(f"r[{rd}] = static_cast<std::int32_t>(r[{rs}]) < static_cast<std::int32_t>(r[{rt}]);")
        elif funct == 43: add(f"r[{rd}] = r[{rs}] < r[{rt}];")
    elif op == 1:
        link = ((rt & 0x1E) == 0x10)
        cond = f"(r[{rs}] & 0x80000000u) == 0" if rt & 1 else f"(r[{rs}] & 0x80000000u) != 0"
        if link: add("r[31] = pc + 8u;")
        add(f"if ({cond}) after = pc + 4u + static_cast<std::uint32_t>({imm * 4});")
    elif op in (2, 3):
        if op == 3: add("r[31] = pc + 8u;")
        add(f"after = (pc & 0xF0000000u) | 0x{(word & 0x03FFFFFF) << 2:08X}u;")
    elif op in (4, 5, 6, 7):
        cond = {4: f"r[{rs}] == r[{rt}]", 5: f"r[{rs}] != r[{rt}]", 6: f"static_cast<std::int32_t>(r[{rs}]) <= 0", 7: f"static_cast<std::int32_t>(r[{rs}]) > 0"}[op]
        add(f"if ({cond}) after = pc + 4u + static_cast<std::uint32_t>({imm * 4});")
    elif op in (8, 9): add(f"r[{rt}] = r[{rs}] + static_cast<std::uint32_t>({imm});")
    elif op == 10: add(f"r[{rt}] = static_cast<std::int32_t>(r[{rs}]) < {imm};")
    elif op == 11: add(f"r[{rt}] = r[{rs}] < static_cast<std::uint32_t>({imm});")
    elif op == 12: add(f"r[{rt}] = r[{rs}] & 0x{word & 0xFFFF:04X}u;")
    elif op == 13: add(f"r[{rt}] = r[{rs}] | 0x{word & 0xFFFF:04X}u;")
    elif op == 14: add(f"r[{rt}] = r[{rs}] ^ 0x{word & 0xFFFF:04X}u;")
    elif op == 15: add(f"r[{rt}] = 0x{(word & 0xFFFF) << 16:08X}u;")
    elif op == 16:
        if rs == 0:
            value = f"c.status" if rd == 12 else f"c.cause" if rd == 13 else f"c.epc" if rd == 14 else "0x1Fu" if rd == 15 else "0u"
            add(f"r[{rt}] = {value};")
        elif rs == 4 and rd == 12:
            add("c.pc = next; c.npc = after; r[0] = 0;")
            add(f"ps2::iop::kernel::set_status(c, r[{rt}]);")
            add("r[0] = 0; return;")
        elif rs == 4 and rd == 13: add(f"c.cause = r[{rt}];")
        elif rs == 4 and rd == 14: add(f"c.epc = r[{rt}];")
        elif (word & 63) == 0x10: add("c.status = (c.status & ~0xFu) | ((c.status >> 2) & 0xFu);")
    elif op in (32, 33, 34, 35, 36, 37, 38, 40, 41, 42, 43, 46):
        addr = f"r[{rs}] + static_cast<std::uint32_t>({imm})"
        if op == 32: add(f"r[{rt}] = static_cast<std::uint32_t>(static_cast<std::int32_t>(static_cast<std::int8_t>(ps2::iop::read8({addr}))));")
        elif op == 33: add(f"r[{rt}] = static_cast<std::uint32_t>(static_cast<std::int32_t>(static_cast<std::int16_t>(ps2::iop::read16({addr}))));")
        elif op == 35: add(f"r[{rt}] = ps2::iop::read32({addr});")
        elif op == 36: add(f"r[{rt}] = ps2::iop::read8({addr});")
        elif op == 37: add(f"r[{rt}] = ps2::iop::read16({addr});")
        elif op in (34, 38):
            shift = f"(3u - ({addr} & 3u)) * 8u" if op == 34 else f"({addr} & 3u) * 8u"
            add(f"const std::uint32_t a = {addr}, shift = {shift}, mem = ps2::iop::read32(a & ~3u);")
            if op == 34: add(f"r[{rt}] = (mem << shift) | (shift ? (r[{rt}] & ((1u << shift) - 1u)) : 0u);")
            else: add(f"r[{rt}] = (mem >> shift) | (shift ? (r[{rt}] & ~(0xFFFFFFFFu >> shift)) : 0u);")
        elif op == 40: add(f"ps2::iop::write8({addr}, static_cast<std::uint8_t>(r[{rt}]));")
        elif op == 41: add(f"ps2::iop::write16({addr}, static_cast<std::uint16_t>(r[{rt}]));")
        elif op == 43: add(f"ps2::iop::write32({addr}, r[{rt}]);")
        elif op in (42, 46):
            shift = f"(3u - ({addr} & 3u)) * 8u" if op == 42 else f"({addr} & 3u) * 8u"
            add(f"const std::uint32_t a = {addr}, shift = {shift}, mem = ps2::iop::read32(a & ~3u);")
            if op == 42: add(f"ps2::iop::write32(a & ~3u, (r[{rt}] >> shift) | (shift ? (mem & ~(0xFFFFFFFFu >> shift)) : 0u));")
            else: add(f"ps2::iop::write32(a & ~3u, (r[{rt}] << shift) | (shift ? (mem & ((1u << shift) - 1u)) : 0u));")
    elif op == 47:
        pass
    else:
        raise ConversionError(f"cannot emit instruction {word:08X} at 0x{address:08X}")

    lines.extend(("    r[0] = 0;", "    c.pc = next;", "    c.npc = after;", "}"))
    return "\n".join(lines)


def scan(snapshot: Snapshot, additional_roots: list[int], instruction_limit: int) -> set[tuple[int, int]]:
    roots = [snapshot.entry, *additional_roots]
    pending = deque((key(root), key(root + 4)) for root in roots)
    seen: set[tuple[int, int]] = set()
    instructions: set[tuple[int, int]] = set()

    def include(address: int) -> None:
        pc = key(address)
        word = snapshot.word(pc)
        if (word >> 26) == 63:
            return
        instruction_kind(word)  # Reject reachable operations the emitter cannot represent.
        entry = (pc, word)
        if entry not in instructions:
            if len(instructions) >= instruction_limit:
                raise ConversionError(
                    f"reachable IOP code exceeds the {instruction_limit}-instruction limit; review roots and raise --max-instructions if appropriate"
                )
            instructions.add(entry)

    while pending:
        pc, npc = pending.popleft()
        state = (pc, npc)
        if state in seen:
            continue
        seen.add(state)
        word = snapshot.word(pc)
        if (word >> 26) == 63:
            continue
        include(pc)
        kind = instruction_kind(word)
        if kind == "special" and (word & 63) in (8, 9):
            include(npc)  # The branch delay instruction is reachable; its dynamic successor is discovered on a later capture.
            if (word & 63) == 9:
                ret = key(pc + 8)
                pending.append((ret, key(ret + 4)))
            continue
        successors, _ = transfer_states(pc, npc, word)
        pending.extend(successors)
    return instructions


def write_output(output: Path, instructions: set[tuple[int, int]], module_layouts: list[dict[str, object]]) -> None:
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise ConversionError(f"output directory is not empty: {output}")
    ordered = sorted(instructions)
    function_names = {(pc, word): f"iop_{pc:08X}_{word:08X}" for pc, word in ordered}
    try:
        for start in range(0, len(ordered), CHUNK_INSTRUCTIONS):
            group = ordered[start : start + CHUNK_INSTRUCTIONS]
            source = [
                '#include "iop/iop.hpp"',
                '#include "iop/kernel.hpp"',
                "#include <cstdint>",
                "#include <cstdio>",
                "",
            ]
            source.extend(emit_instruction(function_names[(pc, word)], pc, word) for pc, word in group)
            path = output / f"iop_{start // CHUNK_INSTRUCTIONS:03d}.cpp"
            path.write_text("\n\n".join(source) + "\n", encoding="ascii", newline="\n")

        table = ['#include "iop/iop.hpp"', "#include <cstddef>", "#include <cstdint>", ""]
        for name in function_names.values():
            table.append(f"void {name}(ps2::iop::Cpu &, std::int64_t &);")
        if ordered:
            table.append("\nstatic const ps2::iop::NativeInstructionEntry kNativeIopInstructions[] = {")
            for pc, word in ordered:
                table.append(f"    {{0x{pc:08X}u, 0x{word:08X}u, {function_names[(pc, word)]}}},")
            table.append("};")
            table.append("\nbool register_generated_iop() {")
            table.append("    return ps2::iop::register_native_instructions(kNativeIopInstructions, sizeof(kNativeIopInstructions) / sizeof(kNativeIopInstructions[0]));")
        else:
            table.append("\nbool register_generated_iop() {")
            table.append("    return ps2::iop::register_native_instructions(nullptr, 0);")
        table.append("}")
        (output / "iop_table.cpp").write_text("\n".join(table) + "\n", encoding="ascii", newline="\n")

        module_table = ['#include "iop/iop.hpp"', "#include <cstddef>", "#include <cstdint>", ""]
        if module_layouts:
            module_table.append("static const ps2::iop::NativeModuleLayout kNativeIopModuleLayouts[] = {")
            for module in sorted(module_layouts, key=lambda item: int(item["base"])):
                module_table.append(
                    f"    {{{json.dumps(str(module['name']))}, 0x{int(module['base']):08X}u, "
                    f"{int(module['image_bytes'])}u, {int(module['allocation_bytes'])}u}},"
                )
            module_table.extend([
                "};",
                "",
                "bool register_generated_iop_modules() {",
                "    return ps2::iop::register_native_module_layouts(kNativeIopModuleLayouts, sizeof(kNativeIopModuleLayouts) / sizeof(kNativeIopModuleLayouts[0]));",
                "}",
            ])
        else:
            module_table.append("bool register_generated_iop_modules() { return true; }")
        (output / "iop_module_table.cpp").write_text("\n".join(module_table) + "\n", encoding="ascii", newline="\n")
        (output / "ioprecomp.strict-aot").write_text("ioprecomp 1 strict-aot\n", encoding="ascii", newline="\n")
    except (OSError, UnicodeError) as exc:
        raise ConversionError(f"cannot write generated IOP output: {exc}") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshots", nargs="+", type=Path, help="PS2WIOP1 snapshot file(s) or a folder containing them")
    parser.add_argument("output", type=Path, help="empty output directory for Wii C++ source")
    parser.add_argument("--entry", action="append", type=parse_address, default=[], help="additional IOP root PC (repeatable)")
    parser.add_argument(
        "--max-instructions",
        type=parse_instruction_limit,
        default=DEFAULT_MAX_INSTRUCTIONS,
        help=f"maximum distinct native IOP entries (default: {DEFAULT_MAX_INSTRUCTIONS}; runtime limit: {MAX_TABLE_INSTRUCTIONS})",
    )
    parser.add_argument("--strict-aot", action="store_true", help="reject every reachable unsupported instruction")
    args = parser.parse_args(argv)
    if not args.strict_aot:
        parser.error("--strict-aot is required for Wii-native output")

    try:
        paths: list[Path] = []
        # The linker describes a single initialized RAM image. Other snapshots
        # may predate a module load, leaving zero-filled slots at those addresses.
        linked_roots: dict[Path, list[int]] = {}
        module_layouts_by_name: dict[str, dict[str, object]] = {}
        for source in args.snapshots:
            if source.is_dir():
                paths.extend(sorted(source.glob("iop-*.bin")))
                manifest_path = source / "link-report.json"
                if manifest_path.is_file():
                    try:
                        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError) as exc:
                        raise ConversionError(f"cannot read IRX link report {manifest_path}: {exc}") from exc
                    if manifest.get("tool") != "ps2wii-irx-link":
                        raise ConversionError(f"{manifest_path}: not a ps2wii-irx-link report")
                    roots = manifest.get("entry_roots")
                    if not isinstance(roots, list) or any(not isinstance(root, str) for root in roots):
                        raise ConversionError(f"{manifest_path}: malformed entry_roots list")
                    try:
                        linked_image = source / "iop-irx-linked.bin"
                        if not linked_image.is_file():
                            raise ConversionError(f"{manifest_path}: missing linked IOP image {linked_image.name}")
                        linked_roots[linked_image.resolve()] = [int(root, 0) for root in roots]
                    except ValueError as exc:
                        raise ConversionError(f"{manifest_path}: invalid entry root: {exc}") from exc
                    modules = manifest.get("modules")
                    if not isinstance(modules, list):
                        raise ConversionError(f"{manifest_path}: malformed modules list")
                    for module in modules:
                        if not isinstance(module, dict) or not isinstance(module.get("name"), str):
                            raise ConversionError(f"{manifest_path}: malformed module placement record")
                        try:
                            layout = {
                                "name": module["name"],
                                "base": int(module["base"], 0),
                                "image_bytes": int(module["image_bytes"]),
                                "allocation_bytes": int(module["allocation_bytes"]),
                            }
                        except (KeyError, TypeError, ValueError) as exc:
                            raise ConversionError(f"{manifest_path}: invalid module placement record: {exc}") from exc
                        key = str(layout["name"]).strip().casefold()
                        old = module_layouts_by_name.get(key)
                        if old is not None and old != layout:
                            raise ConversionError(f"conflicting native IOP placement records for module {layout['name']}")
                        module_layouts_by_name[key] = layout
            else:
                paths.append(source)
        if not paths:
            raise ConversionError("no IOP snapshot files found")
        merged: set[tuple[int, int]] = set()
        for path in paths:
            snapshot = Snapshot.read(path)
            roots = [*args.entry, *linked_roots.get(path.resolve(), [])]
            current = scan(snapshot, roots, args.max_instructions)
            merged.update(current)
            if len(merged) > args.max_instructions:
                raise ConversionError(
                    f"combined snapshots exceed the {args.max_instructions}-instruction limit; review inputs and raise --max-instructions if appropriate"
                )
        write_output(args.output, merged, list(module_layouts_by_name.values()))
        print(f"{len(merged)} native IOP instruction entries from {len(paths)} snapshot(s)")
        return 0
    except ConversionError as exc:
        print(f"ioprecomp: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
