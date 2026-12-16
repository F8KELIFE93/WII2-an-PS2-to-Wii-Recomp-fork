#!/usr/bin/env python3
"""Report metadata, imports, exports, and relocations from PS2 IOP IRX files.

This is an analysis stage only. It does not relocate or translate guest code.
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import struct
import sys


ET_SCE_IRX = 0xFF80
EM_MIPS = 8
PT_LOAD = 1
SHT_SYMTAB = 2
SHT_STRTAB = 3
SHT_NOBITS = 8
SHT_REL = 9
SHT_SCE_IOPMOD = 0x70000080
IMPORT_MAGIC = 0x41E00000
EXPORT_MAGIC = 0x41C00000
IMPORT_STUB_JR_RA = 0x03E00008
IMPORT_STUB_LI_ZERO = 0x24000000


class IrxError(ValueError):
    pass


def checked_range(data: bytes, offset: int, size: int, label: str) -> bytes:
    if offset < 0 or size < 0 or offset > len(data) or size > len(data) - offset:
        raise IrxError(f"{label} lies outside the file (offset=0x{offset:X}, size=0x{size:X})")
    return data[offset : offset + size]


def read_c_string(data: bytes, offset: int, limit: int, label: str) -> str:
    if offset < 0 or offset >= limit or limit > len(data):
        raise IrxError(f"{label} has an invalid string offset")
    end = data.find(b"\0", offset, limit)
    if end < 0:
        raise IrxError(f"{label} is not NUL-terminated")
    try:
        return data[offset:end].decode("ascii")
    except UnicodeDecodeError as exc:
        raise IrxError(f"{label} is not ASCII") from exc


def parse_irx(path: Path) -> dict[str, object]:
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise IrxError(f"cannot read {path}: {exc}") from exc
    if len(data) < 52 or data[:4] != b"\x7fELF":
        raise IrxError("not an ELF32 IRX file")
    if data[4] != 1 or data[5] != 1 or data[6] != 1:
        raise IrxError("expected ELF32, little-endian, version 1")

    (elf_type, machine, version, entry, phoff, shoff, flags, ehsize, phentsize,
     phnum, shentsize, shnum, shstrndx) = struct.unpack_from("<HHIIIIIHHHHHH", data, 16)
    if elf_type != ET_SCE_IRX or machine != EM_MIPS or version != 1:
        raise IrxError(f"expected Sony IOP IRX (type 0xFF80, MIPS); got type 0x{elf_type:04X}, machine {machine}")
    if ehsize < 52 or shentsize < 40 or not shnum or shstrndx >= shnum:
        raise IrxError("unsupported or malformed ELF section table")
    if phnum != 2 or phentsize < 32:
        raise IrxError("expected the PS2SDK IRX module and load program headers")
    checked_range(data, phoff, phentsize * phnum, "program-header table")
    program_headers = [
        struct.unpack_from("<IIIIIIII", data, phoff + i * phentsize)
        for i in range(phnum)
    ]
    module_phdr, load_phdr = program_headers
    if module_phdr[0] != SHT_SCE_IOPMOD or load_phdr[0] != PT_LOAD:
        raise IrxError("program headers do not describe a PS2 IOP module followed by its load image")
    if load_phdr[4] > load_phdr[5]:
        raise IrxError("IRX load image file size exceeds its memory size")
    checked_range(data, load_phdr[1], load_phdr[4], "IRX load image")
    checked_range(data, shoff, shentsize * shnum, "section table")

    raw_sections = [
        struct.unpack_from("<IIIIIIIIII", data, shoff + i * shentsize)
        for i in range(shnum)
    ]
    name_section = raw_sections[shstrndx]
    if name_section[1] != SHT_STRTAB:
        raise IrxError("section-name table is not a string table")
    names = checked_range(data, name_section[4], name_section[5], "section-name table")

    sections: list[dict[str, object]] = []
    for index, item in enumerate(raw_sections):
        name_offset, section_type, section_flags, address, offset, size, link, info, align, entsize = item
        name = read_c_string(names, name_offset, len(names), f"section {index} name") if name_offset else ""
        if section_type != SHT_NOBITS:
            checked_range(data, offset, size, f"section {name or index}")
        sections.append({
            "index": index, "name": name, "type": section_type, "flags": section_flags,
            "address": address, "offset": offset, "size": size, "link": link,
            "info": info, "alignment": align, "entry_size": entsize,
        })

    module_sections = [s for s in sections if s["name"] == ".iopmod" or s["type"] == SHT_SCE_IOPMOD]
    if len(module_sections) != 1:
        raise IrxError(f"expected one .iopmod section, found {len(module_sections)}")
    module_section = module_sections[0]
    module_bytes = checked_range(data, int(module_section["offset"]), int(module_section["size"]), ".iopmod")
    if int(module_section["offset"]) != module_phdr[1] or int(module_section["size"]) > module_phdr[4]:
        raise IrxError(".iopmod section does not match the IRX module program header")
    if len(module_bytes) < 0x1B:
        raise IrxError(".iopmod section is too short for its standard metadata")
    (module_id_pointer, module_entry, gp, text_size, data_size, bss_size) = struct.unpack_from("<IIIIII", module_bytes)
    module_version = struct.unpack_from("<H", module_bytes, 0x18)[0]
    module_name = read_c_string(module_bytes, 0x1A, len(module_bytes), ".iopmod module name")

    symbol_counts: dict[int, int] = {}
    for section in sections:
        if section["type"] != SHT_SYMTAB:
            continue
        entsize = int(section["entry_size"])
        size = int(section["size"])
        if entsize < 16 or size % entsize:
            raise IrxError(f"malformed symbol table {section['name']}")
        symbol_counts[int(section["index"])] = size // entsize

    relocations: list[dict[str, object]] = []
    relocation_sites: dict[str, dict[int, set[int]]] = {}
    for section in sections:
        if section["type"] != SHT_REL:
            continue
        entsize = int(section["entry_size"])
        size = int(section["size"])
        if entsize < 8 or size % entsize:
            raise IrxError(f"malformed relocation section {section['name']}")
        target_index, symtab_index = int(section["info"]), int(section["link"])
        if target_index >= len(sections) or symtab_index not in symbol_counts:
            raise IrxError(f"relocation section {section['name']} has invalid section links")
        target_name = str(sections[target_index]["name"])
        counts: Counter[int] = Counter()
        symbol_refs = 0
        payload = checked_range(data, int(section["offset"]), size, str(section["name"]))
        for offset in range(0, size, entsize):
            relocation_offset, info = struct.unpack_from("<II", payload, offset)
            symbol_index, relocation_type = info >> 8, info & 0xFF
            # PS2 loadcore applies IRX relocation offsets from the beginning of
            # the contiguous PT_LOAD image, not from sh_info's target section.
            width = 0 if relocation_type == 0 else 4
            image_size = load_phdr[5]
            if relocation_offset > image_size or width > image_size - relocation_offset:
                raise IrxError(f"{section['name']} image relocation offset 0x{relocation_offset:X} exceeds PT_LOAD")
            if symbol_index >= symbol_counts[symtab_index]:
                raise IrxError(f"{section['name']} references missing symbol {symbol_index}")
            counts[relocation_type] += 1
            symbol_refs += symbol_index != 0
            relocation_sites.setdefault(target_name, {}).setdefault(relocation_offset, set()).add(relocation_type)
        relocations.append({
            "section": section["name"], "target_section": target_name,
            "count": sum(counts.values()),
            "types": {str(kind): count for kind, count in sorted(counts.items())},
            "nonzero_symbol_references": symbol_refs,
        })

    tables: list[dict[str, object]] = []
    text_sections = [s for s in sections if s["name"] == ".text"]
    if len(text_sections) > 1:
        raise IrxError("multiple .text sections are unsupported")
    if text_sections:
        text_section = text_sections[0]
        text = checked_range(data, int(text_section["offset"]), int(text_section["size"]), ".text")
        markers: list[tuple[int, int]] = []
        for offset in range(0, len(text) - 19, 4):
            magic = struct.unpack_from("<I", text, offset)[0]
            if magic in (IMPORT_MAGIC, EXPORT_MAGIC):
                name_bytes = text[offset + 12 : offset + 20].split(b"\0", 1)[0]
                if name_bytes and all(0x21 <= byte <= 0x7E for byte in name_bytes):
                    markers.append((offset, magic))
        for marker_index, (offset, magic) in enumerate(markers):
            end = markers[marker_index + 1][0] if marker_index + 1 < len(markers) else len(text)
            _magic, link, table_version, mode = struct.unpack_from("<IIHH", text, offset)
            raw_name = text[offset + 12 : offset + 20].split(b"\0", 1)[0]
            name = raw_name.decode("ascii")
            table: dict[str, object] = {
                "kind": "import" if magic == IMPORT_MAGIC else "export",
                "section_offset": offset,
                "image_address": int(text_section["address"]) + offset - load_phdr[2],
                "raw_link_pointer_addend": link, "version": table_version, "mode": mode, "library": name,
            }
            cursor = offset + 20
            if magic == IMPORT_MAGIC:
                ordinals: list[int] = []
                terminated = False
                while cursor + 8 <= end:
                    jump, ordinal_instruction = struct.unpack_from("<II", text, cursor)
                    if jump == 0 and ordinal_instruction == 0:
                        terminated = True
                        break
                    if jump != IMPORT_STUB_JR_RA or ordinal_instruction & 0xFFFF0000 != IMPORT_STUB_LI_ZERO:
                        break
                    ordinals.append(ordinal_instruction & 0xFFFF)
                    cursor += 8
                table["ordinals"] = ordinals
                table["terminated_by_zero_pair"] = terminated
            else:
                pointers: list[int] = []
                terminated = False
                while cursor + 4 <= end:
                    pointer = struct.unpack_from("<I", text, cursor)[0]
                    image_offset = int(text_section["address"]) + cursor - load_phdr[2]
                    pointer_is_rebased = 2 in relocation_sites.get(".text", {}).get(image_offset, set())
                    if pointer == 0 and not pointer_is_rebased:
                        terminated = True
                        break
                    pointers.append(pointer)
                    cursor += 4
                table["raw_function_pointer_addends"] = pointers
                table["terminated_by_zero"] = terminated
            tables.append(table)

    symtab_summary: list[dict[str, object]] = []
    for section in sections:
        if section["type"] != SHT_SYMTAB:
            continue
        count = symbol_counts[int(section["index"])]
        strtab_index = int(section["link"])
        if strtab_index >= len(sections) or sections[strtab_index]["type"] != SHT_STRTAB:
            raise IrxError(f"symbol table {section['name']} has an invalid string-table link")
        strtab_section = sections[strtab_index]
        strtab = checked_range(data, int(strtab_section["offset"]), int(strtab_section["size"]), "symbol strings")
        payload = checked_range(data, int(section["offset"]), int(section["size"]), str(section["name"]))
        named = functions = 0
        for offset in range(0, int(section["size"]), int(section["entry_size"])):
            name_offset, _value, _size, info, _other, _index = struct.unpack_from("<IIIBBH", payload, offset)
            if name_offset:
                read_c_string(strtab, name_offset, len(strtab), "symbol name")
                named += 1
                functions += (info & 0xF) == 2
        symtab_summary.append({"section": section["name"], "count": count, "named": named, "functions": functions})

    return {
        "path": str(path), "format": "PS2 IOP IRX", "elf_type": f"0x{elf_type:04X}",
        "machine": "MIPS R3000/IOP", "flags": f"0x{flags:08X}", "elf_entry": f"0x{entry:08X}",
        "module": {
            "name": module_name, "version": f"0x{module_version:04X}",
            "relative_entry": f"0x{module_entry:08X}", "relative_gp": f"0x{gp:08X}",
            "text_bytes": text_size, "data_bytes": data_size, "bss_bytes": bss_size,
            "relative_module_id_pointer": f"0x{module_id_pointer:08X}",
        },
        "load_image": {
            "virtual_address": f"0x{load_phdr[2]:08X}",
            "file_bytes": load_phdr[4], "memory_bytes": load_phdr[5],
            "alignment": load_phdr[7],
        },
        "sections": [
            {"index": s["index"], "name": s["name"], "type": f"0x{int(s['type']):08X}",
             "address": f"0x{int(s['address']):08X}", "size": s["size"], "flags": f"0x{int(s['flags']):08X}"}
            for s in sections
        ],
        "symbol_tables": symtab_summary, "relocations": relocations, "libraries": tables,
        "library_table_detection": "word-aligned import/export magic plus IRX stub signatures",
        "analysis_only": True,
    }


def input_paths(sources: list[Path]) -> list[Path]:
    paths: list[Path] = []
    for source in sources:
        if source.is_dir():
            paths.extend(path for path in source.rglob("*") if path.is_file() and path.suffix.lower() == ".irx")
        else:
            paths.append(source)
    unique = {path.resolve() for path in paths}
    return sorted(unique, key=lambda path: str(path).casefold())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", nargs="+", type=Path, help="IRX files or folders to inspect")
    args = parser.parse_args(argv)
    modules: list[dict[str, object]] = []
    errors: list[str] = []
    paths = input_paths(args.inputs)
    if not paths:
        errors.append("no .IRX files found in the supplied inputs")
    for path in paths:
        try:
            modules.append(parse_irx(path))
        except (IrxError, OSError) as exc:
            errors.append(f"{path}: {exc}")
    result = {
        "tool": "ps2wii-irx-inspect", "analysis_only": True,
        "relocation_applied": False, "native_code_generated": False,
        "modules": modules, "errors": errors,
    }
    json.dump(result, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 2 if errors or not modules else 0


if __name__ == "__main__":
    raise SystemExit(main())
