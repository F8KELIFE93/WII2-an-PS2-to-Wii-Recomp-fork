#!/usr/bin/env python3
"""Package a Wii ELF while keeping MEM1 and MEM2 zero-fill ranges separate."""

from __future__ import annotations

import struct
import sys
from pathlib import Path

DOL_HEADER_SIZE = 0x100
MAX_TEXT = 7
MAX_DATA = 11
PT_LOAD = 1
PF_X = 1
SHT_NOBITS = 8
SHF_ALLOC = 2
SHF_TLS = 0x400
MEM1_START, MEM1_END = 0x80000000, 0x81800000
MEM2_START, MEM2_END = 0x90000000, 0x933E0000  # libogc reserves the upper MEM2 window.


def fail(message: str) -> "NoReturn":
    raise SystemExit(f"package_dol: {message}")


def align32(value: int) -> int:
    return (value + 31) & ~31


def in_wii_ram(address: int, size: int) -> bool:
    end = address + size
    return (MEM1_START <= address and end <= MEM1_END) or (MEM2_START <= address and end <= MEM2_END)


def read_elf(path: Path):
    data = path.read_bytes()
    if len(data) < 52 or data[:4] != b"\x7fELF" or data[4:6] != b"\x01\x02":
        fail("expected a 32-bit, big-endian PowerPC ELF")
    (etype, machine, version, entry, phoff, shoff, _flags, ehsize,
     phentsize, phnum, shentsize, shnum, shstrndx) = struct.unpack_from(">HHIIIIIHHHHHH", data, 16)
    if etype != 2 or machine != 20 or version != 1 or ehsize != 52:
        fail("input is not a linked 32-bit PowerPC executable")
    if phentsize < 32 or shentsize < 40 or phnum == 0 or shnum == 0 or shstrndx >= shnum:
        fail("ELF header tables are missing or malformed")
    if phoff + phentsize * phnum > len(data) or shoff + shentsize * shnum > len(data):
        fail("ELF table extends past end of file")

    loads = []
    for i in range(phnum):
        p_type, offset, _vaddr, paddr, filesz, memsz, flags, _align = struct.unpack_from(">IIIIIIII", data, phoff + i * phentsize)
        if p_type != PT_LOAD or (filesz == 0 and memsz == 0):
            continue
        if filesz > memsz or offset + filesz > len(data):
            fail(f"load segment {i} has invalid file or memory size")
        if filesz:
            if memsz != filesz:
                fail(f"load segment {i} mixes initialized data with trailing BSS")
            loads.append((bool(flags & PF_X), paddr, data[offset:offset + filesz]))

    shstr = struct.unpack_from(">IIIIIIIIII", data, shoff + shstrndx * shentsize)
    names_offset, names_size = shstr[4], shstr[5]
    names = data[names_offset:names_offset + names_size]
    nobits = []
    for i in range(shnum):
        name_off, section_type, flags, address, _offset, size, _link, _info, _align, _entsize = struct.unpack_from(">IIIIIIIIII", data, shoff + i * shentsize)
        if section_type != SHT_NOBITS or not (flags & SHF_ALLOC) or size == 0:
            continue
        if flags & SHF_TLS:
            fail("ELF TLS sections are unsupported by DOL; route Wii thread-local variables through libogc thread keys")
        end = address + size
        if not in_wii_ram(address, size):
            fail(f"zero-fill section at 0x{address:08x} is outside available Wii RAM")
        name_end = names.find(b"\0", name_off)
        name = names[name_off:name_end].decode("ascii", "replace") if name_end >= name_off else f"section {i}"
        nobits.append((address, end, name))

    if not loads:
        fail("ELF has no file-backed load segments")
    text = [(address, payload) for executable, address, payload in loads if executable]
    initialized = [(address, payload) for executable, address, payload in loads if not executable]
    if not text:
        fail("ELF has no executable load segment")
    if not any(address <= entry < address + len(payload) for address, payload in text):
        fail(f"entry point 0x{entry:08x} is outside executable segments")

    mem1_zero = sorted((start, end) for start, end, _ in nobits if MEM1_START <= start and end <= MEM1_END)
    mem2_zero = sorted((start, end, name) for start, end, name in nobits if MEM2_START <= start and end <= MEM2_END)
    bss_addr = bss_size = 0
    if mem1_zero:
        bss_addr = mem1_zero[0][0]
        bss_end = bss_addr
        for start, end in mem1_zero:
            if start < bss_end:
                fail("overlapping MEM1 zero-fill sections")
            bss_end = end
        bss_size = bss_end - bss_addr

    zero_data = []
    for start, end, _name in mem2_zero:
        if zero_data and start <= zero_data[-1][0] + zero_data[-1][1]:
            previous, length = zero_data[-1]
            zero_data[-1] = (previous, max(previous + length, end) - previous)
        else:
            zero_data.append((start, end - start))

    sections = []
    intervals = []
    for executable, items in ((True, text), (False, initialized)):
        for address, payload in items:
            if address % 32 or len(payload) % 32:
                fail(f"file-backed segment at 0x{address:08x} is not DOL-aligned")
            if not in_wii_ram(address, len(payload)):
                fail(f"load segment at 0x{address:08x} is outside available Wii RAM")
            sections.append((executable, address, payload, len(payload)))
            intervals.append((address, address + len(payload)))
    for address, size in zero_data:
        padded = align32(size)
        if address % 32 or not in_wii_ram(address, padded):
            fail(f"MEM2 zero-fill segment at 0x{address:08x} is not DOL-aligned or exceeds usable RAM")
        sections.append((False, address, None, padded))
        intervals.append((address, address + padded))
    if bss_size:
        intervals.append((bss_addr, bss_addr + bss_size))
    intervals.sort()
    for left, right in zip(intervals, intervals[1:]):
        if left[1] > right[0]:
            fail(f"Wii load ranges overlap at 0x{right[0]:08x}")

    text_sections = [section for section in sections if section[0]]
    data_sections = [section for section in sections if not section[0]]
    if len(text_sections) > MAX_TEXT or len(data_sections) > MAX_DATA:
        fail(f"ELF needs {len(text_sections)} text and {len(data_sections)} data sections; DOL limits are 7 and 11")
    return data, entry, text_sections, data_sections, bss_addr, bss_size


def verify_dol(path: Path) -> None:
    image = path.read_bytes()
    if len(image) < DOL_HEADER_SIZE:
        fail("written DOL is shorter than its header")

    def word(offset: int) -> int:
        return struct.unpack_from(">I", image, offset)[0]

    ranges = []
    executable = []
    for is_text, count, offsets, addresses, sizes in (
        (True, MAX_TEXT, 0x00, 0x48, 0x90),
        (False, MAX_DATA, 0x1C, 0x64, 0xAC),
    ):
        for index in range(count):
            offset, address, size = word(offsets + 4 * index), word(addresses + 4 * index), word(sizes + 4 * index)
            if not size:
                if offset or address:
                    fail("unused DOL section has a nonzero offset or address")
                continue
            if offset < DOL_HEADER_SIZE or offset % 32 or address % 32 or size % 32:
                fail(f"DOL section {index} is not 32-byte aligned")
            if offset + size > len(image) or not in_wii_ram(address, size):
                fail(f"DOL section {index} is truncated or outside available Wii RAM")
            ranges.append((address, address + size))
            if is_text:
                executable.append((address, address + size))

    bss_address, bss_size, entry = word(0xD8), word(0xDC), word(0xE0)
    if bss_size:
        if not in_wii_ram(bss_address, bss_size):
            fail("DOL BSS range is outside available Wii RAM")
        ranges.append((bss_address, bss_address + bss_size))
    ranges.sort()
    for left, right in zip(ranges, ranges[1:]):
        if left[1] > right[0]:
            fail(f"DOL memory ranges overlap at 0x{right[0]:08x}")
    if not any(start <= entry < end for start, end in executable):
        fail(f"DOL entry point 0x{entry:08x} is outside text sections")


def main() -> int:
    if len(sys.argv) != 3:
        fail("usage: package_dol.py INPUT.ELF OUTPUT.DOL")
    source, output = Path(sys.argv[1]), Path(sys.argv[2])
    elf, entry, text, data, bss_addr, bss_size = read_elf(source)
    header = bytearray(DOL_HEADER_SIZE)
    sections = text + data
    file_offset = DOL_HEADER_SIZE
    layout = []
    for is_text, address, payload, size in sections:
        file_offset = align32(file_offset)
        if is_text:
            index = sum(1 for s in layout if s[0])
            offsets_base, addresses_base, sizes_base = 0x00, 0x48, 0x90
        else:
            index = sum(1 for s in layout if not s[0])
            offsets_base, addresses_base, sizes_base = 0x1C, 0x64, 0xAC
        struct.pack_into(">I", header, offsets_base + 4 * index, file_offset)
        struct.pack_into(">I", header, addresses_base + 4 * index, address)
        struct.pack_into(">I", header, sizes_base + 4 * index, size)
        layout.append((is_text, file_offset, payload, size))
        file_offset += size

    struct.pack_into(">II", header, 0xD8, bss_addr, bss_size)
    struct.pack_into(">I", header, 0xE0, entry)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("wb") as stream:
        stream.write(header)
        for _is_text, offset, payload, size in layout:
            if stream.tell() < offset:
                stream.write(b"\0" * (offset - stream.tell()))
            if payload is not None:
                stream.write(payload)
            else:
                remaining = size
                zeros = b"\0" * 65536
                while remaining:
                    count = min(remaining, len(zeros))
                    stream.write(zeros[:count])
                    remaining -= count
    verify_dol(output)
    print(f"DOL written: {output} ({output.stat().st_size} bytes); {len(text)} text, {len(data)} data sections; BSS 0x{bss_addr:08x}+0x{bss_size:x}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
