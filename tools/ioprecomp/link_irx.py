#!/usr/bin/env python3
"""Relocate and link a set of PS2 IRXs into an IOP snapshot for native recompilation.

The generated PS2WIOP1 image is an analysis input for ioprecomp.py. It is not a
PS2 interpreter, a Wii executable, or proof that a game loads these modules.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import struct
import sys

if __package__:
    from .inspect_irx import IrxError, parse_irx
else:
    from inspect_irx import IrxError, parse_irx


RAM_BYTES = 2 << 20
SNAPSHOT_MAGIC = b"PS2WIOP1"
PT_LOAD = 1
SHT_REL = 9
IMPORT_MAGIC = 0x41E00000
EXPORT_MAGIC = 0x41C00000
IMPORT_JR_RA = 0x03E00008
IMPORT_LI_ZERO = 0x24000000
ALIGNMENT = 16
IOP_ALLOC_ALIGNMENT = 0x100
IOP_ALLOC_OVERHEAD = 0x40


class LinkError(ValueError):
    pass


def checked_range(data: bytes, offset: int, size: int, label: str) -> bytes:
    if offset < 0 or size < 0 or offset > len(data) or size > len(data) - offset:
        raise LinkError(f"{label} lies outside the file")
    return data[offset : offset + size]


def align(value: int, boundary: int = ALIGNMENT) -> int:
    return (value + boundary - 1) & ~(boundary - 1)


def module_tables(image: bytearray) -> list[dict[str, object]]:
    markers: list[tuple[int, int, str]] = []
    for offset in range(0, len(image) - 19, 4):
        magic = struct.unpack_from("<I", image, offset)[0]
        if magic not in (IMPORT_MAGIC, EXPORT_MAGIC):
            continue
        name_bytes = bytes(image[offset + 12 : offset + 20]).split(b"\0", 1)[0]
        if name_bytes and all(0x21 <= byte <= 0x7E for byte in name_bytes):
            markers.append((offset, magic, name_bytes.decode("ascii")))

    tables: list[dict[str, object]] = []
    for index, (offset, magic, name) in enumerate(markers):
        end = markers[index + 1][0] if index + 1 < len(markers) else len(image)
        _magic, link, version, mode = struct.unpack_from("<IIHH", image, offset)
        table: dict[str, object] = {
            "kind": "import" if magic == IMPORT_MAGIC else "export",
            "offset": offset,
            "name": name,
            "version": version,
            "mode": mode,
            "raw_link_pointer": link,
            "end": end,
        }
        cursor = offset + 20
        if magic == IMPORT_MAGIC:
            ordinals: list[int] = []
            terminated = False
            while cursor + 8 <= end:
                first, second = struct.unpack_from("<II", image, cursor)
                if first == 0 and second == 0:
                    terminated = True
                    break
                if first != IMPORT_JR_RA or second & 0xFFFF0000 != IMPORT_LI_ZERO:
                    break
                ordinals.append(second & 0xFFFF)
                cursor += 8
            if not terminated:
                raise LinkError(f"malformed or unterminated import table {name} at 0x{offset:X}")
            table["ordinals"] = ordinals
        else:
            pointers: list[int] = []
            terminated = False
            while cursor + 4 <= end:
                pointer = struct.unpack_from("<I", image, cursor)[0]
                if pointer == 0:
                    terminated = True
                    break
                pointers.append(pointer)
                cursor += 4
            if not terminated:
                raise LinkError(f"malformed or unterminated export table {name} at 0x{offset:X}")
            table["pointers"] = pointers
        tables.append(table)
    return tables


def parse_module(path: Path) -> dict[str, object]:
    try:
        data = path.read_bytes()
        metadata = parse_irx(path)
    except (OSError, IrxError) as exc:
        raise LinkError(f"{path}: {exc}") from exc
    phoff = struct.unpack_from("<I", data, 28)[0]
    phentsize, phnum = struct.unpack_from("<HH", data, 42)
    phdrs = [struct.unpack_from("<IIIIIIII", data, phoff + i * phentsize) for i in range(phnum)]
    load = next((ph for ph in phdrs if ph[0] == PT_LOAD), None)
    if load is None:
        raise LinkError(f"{path}: no PT_LOAD segment")
    p_offset, p_vaddr, file_size, segment_memory_size = load[1], load[2], load[4], load[5]
    if p_vaddr != 0:
        raise LinkError(f"{path}: nonzero PT_LOAD virtual address is unsupported")
    module_record = metadata["module"]
    declared_memory_size = sum(int(module_record[key]) for key in ("text_bytes", "data_bytes", "bss_bytes"))
    image_bytes = max(segment_memory_size, declared_memory_size)
    if image_bytes > RAM_BYTES:
        raise LinkError(f"{path}: module exceeds IOP RAM")
    if file_size > segment_memory_size:
        raise LinkError(f"{path}: PT_LOAD file data exceeds its memory size")
    image = bytearray(image_bytes)
    image[:file_size] = checked_range(data, p_offset, file_size, "PT_LOAD image")

    shoff = struct.unpack_from("<I", data, 32)[0]
    shentsize, shnum = struct.unpack_from("<HH", data, 46)
    checked_range(data, shoff, shentsize * shnum, "section table")
    sections = [struct.unpack_from("<IIIIIIIIII", data, shoff + i * shentsize) for i in range(shnum)]
    code_ranges = []
    for _, kind, flags, address, offset, size, *_ in sections:
        # Only file-backed, allocated executable sections within the load image.
        if kind == 1 and flags & 0x6 == 0x6 and size:
            if address + size > file_size or offset != p_offset + address:
                raise LinkError(f"{path}: executable section outside the supported PT_LOAD layout")
            code_ranges.append((address, address + size))
    relocations: list[tuple[int, int]] = []
    for section in sections:
        if section[1] != SHT_REL:
            continue
        offset, size, entsize = section[4], section[5], section[9]
        if entsize < 8 or size % entsize:
            raise LinkError(f"{path}: malformed relocation section")
        payload = checked_range(data, offset, size, "relocation section")
        for position in range(0, size, entsize):
            reloc_offset, info = struct.unpack_from("<II", payload, position)
            reloc_type = info & 0xFF
            # loadcore ignores REL32; every other supported relocation reads
            # a word at the recorded image-relative offset.
            width = 0 if reloc_type in (0, 3) else 4
            if reloc_offset > image_bytes or width > image_bytes - reloc_offset:
                raise LinkError(f"{path}: relocation 0x{reloc_offset:X} exceeds PT_LOAD")
            relocations.append((reloc_offset, reloc_type))

    nonzero_symbols = sum(int(reloc["nonzero_symbol_references"]) for reloc in metadata["relocations"])
    if nonzero_symbols:
        raise LinkError(f"{path}: {nonzero_symbols} relocation(s) reference ELF symbols; only loadcore-style image rebasing is implemented")

    module_name = str(metadata["module"]["name"]).strip()
    if not module_name:
        raise LinkError(f"{path}: empty module name")
    return {
        "path": path,
        "source_bytes": data,
        "metadata": metadata,
        "name": module_name,
        "version": int(str(metadata["module"]["version"]), 16),
        "relative_entry": int(str(metadata["module"]["relative_entry"]), 16),
        "base": 0,
        "image": image,
        "code_ranges": code_ranges,
        "allocation_bytes": 0,
        "relocations": relocations,
        "relocation_counts": {},
        "tables": [],
    }


def apply_relocations(module: dict[str, object]) -> None:
    image: bytearray = module["image"]
    base = int(module["base"])
    relocations: list[tuple[int, int]] = module["relocations"]
    counts: dict[str, int] = {}

    def word_at(offset: int) -> int:
        return struct.unpack_from("<I", image, offset)[0]

    def put_word(offset: int, value: int) -> None:
        struct.pack_into("<I", image, offset, value & 0xFFFFFFFF)

    index = 0
    while index < len(relocations):
        offset, kind = relocations[index]
        counts[str(kind)] = counts.get(str(kind), 0) + 1
        instruction = word_at(offset) if kind not in (0, 3, 6) else 0
        if kind == 0 or kind == 3 or kind == 6:
            pass  # R_MIPS_NONE, R_MIPS_REL32, and paired R_MIPS_LO16.
        elif kind == 1:  # R_MIPS_16, matching the PS2 IOP loadcore formula.
            signed_addend = struct.unpack("<h", struct.pack("<H", instruction & 0xFFFF))[0]
            put_word(offset, (instruction & 0xFFFF0000) | ((base + signed_addend) & 0xFFFF))
        elif kind == 2:  # R_MIPS_32
            put_word(offset, instruction + base)
        elif kind == 4:  # R_MIPS_26
            site = base + offset
            target = ((instruction & 0x03FFFFFF) << 2) | (site & 0xF0000000)
            target = (target + base) & 0xFFFFFFFF
            if (target & 0xF0000000) != ((site + 4) & 0xF0000000):
                raise LinkError(f"{module['path']}: R_MIPS_26 target crosses a 256 MiB jump region")
            put_word(offset, (instruction & 0xFC000000) | ((target >> 2) & 0x03FFFFFF))
        elif kind == 5:  # R_MIPS_HI16 followed by its R_MIPS_LO16 pair.
            if index + 1 >= len(relocations) or relocations[index + 1][1] != 6:
                raise LinkError(f"{module['path']}: R_MIPS_HI16 at 0x{offset:X} lacks the following R_MIPS_LO16")
            low_offset, _ = relocations[index + 1]
            low_word = word_at(low_offset)
            low_addend = struct.unpack("<h", struct.pack("<H", low_word & 0xFFFF))[0]
            value = (((instruction & 0xFFFF) << 16) + low_addend + base) & 0xFFFFFFFF
            high = ((value + 0x8000) >> 16) & 0xFFFF
            put_word(offset, (instruction & 0xFFFF0000) | high)
            put_word(low_offset, (low_word & 0xFFFF0000) | (value & 0xFFFF))
            counts[str(6)] = counts.get(str(6), 0) + 1
            index += 1
        else:
            raise LinkError(f"{module['path']}: unsupported R_MIPS relocation type {kind}")
        index += 1
    module["relocation_counts"] = counts
    module["tables"] = module_tables(image)


def relocated_code_roots(module: dict[str, object]) -> set[int]:
    """Find potential function and jump targets in the rebased module, including callback arrays."""
    base = int(module["base"])
    image = module["image"]
    relocations = module["relocations"]
    # IRX export descriptors and import headers can sit in .text. Only the
    # actual import stubs after their headers contain executable instructions.
    metadata = []
    for table in module["tables"]:
        start = table["offset"]
        length = 20 + (4 * (len(table["pointers"]) + 1) if table["kind"] == "export" else 0)
        metadata.append((start, start + length))

    roots = set()
    for index, (offset, kind) in enumerate(relocations):
        if kind not in (2, 4, 5):
            continue
        word = struct.unpack_from("<I", image, offset)[0]
        if kind == 2:  # R_MIPS_32, including stored function pointers.
            target = word
        elif kind == 4 and word >> 26 in (2, 3):  # J or JAL
            target = ((base + offset + 4) & 0xF0000000) | ((word & 0x03FFFFFF) << 2)
        elif kind == 5 and word >> 26 == 15:  # Paired LUI / ADDIU address construction.
            low = struct.unpack_from("<I", image, relocations[index + 1][0])[0]
            if low >> 26 != 9 or ((low >> 21) & 31) != ((word >> 16) & 31):
                continue
            target = ((word << 16) + (low & 0x7FFF) - (low & 0x8000)) & 0xFFFFFFFF
        else:
            continue
        relative = target - base
        if relative & 3 or not any(start <= relative and relative + 4 <= end for start, end in module["code_ranges"]):
            continue
        if not any(start <= relative < end for start, end in metadata):
            roots.add(target)
    return roots


def runtime_hle_exports(source_root: Path) -> tuple[dict[str, int], dict[str, set[int]]]:
    if not source_root.is_dir():
        raise LinkError(f"native IOP service source directory does not exist: {source_root}")
    contents = "\n".join(
        path.read_text(encoding="utf-8", errors="replace")
        for path in source_root.rglob("*")
        if path.is_file() and path.suffix in (".cpp", ".hpp")
    )
    versions = {name: int(version, 16) for name, version in re.findall(
        r'register_hle_library\(\s*"([^\"]+)"\s*,\s*0x([0-9A-Fa-f]+)', contents
    )}
    ordinals: dict[str, set[int]] = {}
    for name, value in re.findall(r'def\(\s*"([^\"]+)"\s*,\s*(\d+)\s*,', contents):
        ordinals.setdefault(name, set()).add(int(value))
    for variable, values, name in re.findall(
        r'for\s*\(\s*(?:const\s+)?(?:[\w]+\s*::\s*)*[\w]+\s+(\w+)\s*:\s*\{([^}]+)\}\s*\)\s*def\(\s*"([^\"]+)"\s*,\s*\1\s*,',
        contents,
    ):
        for value in re.findall(r"(\d+)u?", values):
            ordinals.setdefault(name, set()).add(int(value))
    return versions, ordinals


def link_modules(modules: list[dict[str, object]], base_start: int, runtime_source: Path) -> dict[str, object]:
    cursor = align(base_start, IOP_ALLOC_ALIGNMENT)
    if cursor < 0x1000 or cursor >= RAM_BYTES:
        raise LinkError("base start must be inside the 2 MiB IOP RAM")
    names: set[str] = set()
    for module in modules:
        name = str(module["name"])
        if name.casefold() in names:
            raise LinkError(f"duplicate IRX module name: {name}")
        names.add(name.casefold())
        image: bytearray = module["image"]
        cursor = align(cursor, IOP_ALLOC_ALIGNMENT)
        allocation_bytes = align(len(image) + IOP_ALLOC_OVERHEAD, IOP_ALLOC_ALIGNMENT)
        if cursor + allocation_bytes > RAM_BYTES:
            raise LinkError(f"IRX set exceeds IOP RAM while placing {name}")
        module["base"] = cursor
        module["allocation_bytes"] = allocation_bytes
        cursor += allocation_bytes
        apply_relocations(module)

    exports: dict[str, dict[str, object]] = {}
    for module in modules:
        for table in module["tables"]:
            if table["kind"] != "export":
                continue
            name = str(table["name"])
            version = int(table["version"])
            # Export pointers in a relocated IRX image are already absolute IOP addresses.
            pointers = [int(pointer) for pointer in table["pointers"]]
            current = exports.get(name)
            if current and int(current["version"]) == version:
                raise LinkError(f"duplicate export library {name} version 0x{version:04X}")
            if not current or version > int(current["version"]):
                exports[name] = {
                    "version": version, "pointers": pointers,
                    "module": str(module["name"]),
                }

    hle_versions, hle_ordinals = runtime_hle_exports(runtime_source)
    unresolved: list[str] = []
    version_overrides: list[dict[str, object]] = []
    bindings: list[dict[str, object]] = []
    roots: set[int] = set()
    for module in modules:
        base = int(module["base"])
        entry = int(module["relative_entry"])
        # IRX entry offsets are relative. Zero starts at the first loaded word.
        if entry & 3 or entry + 4 > len(module["image"]):
            raise LinkError(f"{module['name']}: invalid relative entry 0x{entry:X}")
        roots.add(base + entry)
        module["relocated_roots"] = relocated_code_roots(module)
        roots.update(module["relocated_roots"])
        for table in module["tables"]:
            if table["kind"] == "export":
                roots.update(int(pointer) for pointer in table["pointers"] if int(pointer))
                continue
            name = str(table["name"])
            requested_version = int(table["version"])
            provider = exports.get(name)
            provider_kind = "module"
            provider_module = None
            if provider is not None:
                provider_version = int(provider["version"])
                pointers = list(provider["pointers"])
                provider_module = str(provider["module"])
                if provider_version < requested_version:
                    unresolved.append(f"{module['name']} imports {name} v{requested_version:04X}, but candidate provides v{provider_version:04X}")
                    continue
            else:
                provider_kind = "native_hle"
                provider_version = hle_versions.get(name, -1)
                if provider_version < 0:
                    unresolved.append(f"{module['name']} imports unavailable library {name}")
                    continue
                pointers = []
                if requested_version > provider_version:
                    version_overrides.append({
                        "module": str(module["name"]), "library": name,
                        "requested": f"0x{requested_version:04X}",
                        "runtime_declares": f"0x{provider_version:04X}",
                    })

            ordinals = [int(value) for value in table["ordinals"]]
            if provider_kind == "module":
                for ordinal in ordinals:
                    if ordinal >= len(pointers):
                        unresolved.append(f"{module['name']} imports {name} ordinal {ordinal}, export table has {len(pointers)} entries")
            else:
                supported = hle_ordinals.get(name, set())
                for ordinal in ordinals:
                    if ordinal not in supported:
                        unresolved.append(f"{module['name']} imports unsupported native HLE {name} ordinal {ordinal}")

            image: bytearray = module["image"]
            cursor = int(table["offset"]) + 20
            end = int(table["end"])
            for ordinal in ordinals:
                if provider_kind == "module" and ordinal < len(pointers):
                    target = int(pointers[ordinal])
                    site = base + cursor
                    if (target & 0xF0000000) != ((site + 4) & 0xF0000000):
                        unresolved.append(f"{module['name']} import {name}#{ordinal} crosses a MIPS J region")
                    else:
                        struct.pack_into("<II", image, cursor,
                                         0x08000000 | ((target >> 2) & 0x03FFFFFF), 0)
                # Native HLE import stubs remain in their original IRX form.
                # PS2 loadcore (or this project's Wii-native module loader) must
                # bind the library+ordinal to a runtime HLE ID before execution.
                cursor += 8
            if cursor > end:
                unresolved.append(f"{module['name']} import table {name} extends past the next table")
            bindings.append({
                "module": str(module["name"]), "library": name,
                "requested_version": f"0x{requested_version:04X}",
                "provider": provider_kind, "provider_module": provider_module,
                "provider_version": f"0x{provider_version:04X}",
                "ordinals": ordinals,
            })

    if unresolved:
        detail = "\n  ".join(sorted(set(unresolved)))
        raise LinkError(f"IRX imports could not be linked safely:\n  {detail}")
    if not roots:
        raise LinkError("no module entry points or exported code roots were found")

    ram = bytearray(RAM_BYTES)
    for module in modules:
        base = int(module["base"])
        image = module["image"]
        ram[base : base + len(image)] = image
    sorted_roots = sorted(roots)
    entry = sorted_roots[0]
    snapshot = SNAPSHOT_MAGIC + struct.pack("<III", 1, entry, RAM_BYTES) + ram
    return {
        "snapshot": snapshot,
        "entry_roots": [f"0x{root:08X}" for root in sorted_roots],
        "modules": [
            {
                "source": str(module["path"]), "name": str(module["name"]),
                "version": f"0x{int(module['version']):04X}",
                "base": f"0x{int(module['base']):08X}",
                "image_bytes": len(module["image"]),
                "allocation_bytes": int(module["allocation_bytes"]),
                "relative_entry": f"0x{int(module['relative_entry']):08X}",
                "relocated_code_targets": len(module["relocated_roots"]),
                "relocations": module["relocation_counts"],
                "imports": sum(len(t["ordinals"]) for t in module["tables"] if t["kind"] == "import"),
                "exports": sum(len(t["pointers"]) for t in module["tables"] if t["kind"] == "export"),
            }
            for module in modules
        ],
        "bindings": bindings,
        "hle_version_overrides": version_overrides,
        "analysis_only": True,
        "relocations_applied": True,
        "module_imports_linked_for_static_reachability": True,
        "native_hle_imports_deferred_to_runtime": True,
        "native_code_generated": False,
        "runtime_load_addresses_verified": False,
        "unverified": [
            "the deterministic module addresses must be enforced by the Wii IOP loader before this table can be linked into a DOL",
            "HLE version overrides are ordinal-matched, but their behavior has not been validated in SOTC",
            "these candidate IRXs have not been proven to load in this game's execution",
            "indirect IOP control-flow targets may require runtime snapshots and additional roots",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", nargs="+", type=Path, help="IRX files or folders to link into one analysis image")
    parser.add_argument("--output", "-o", type=Path, required=True, help="new output directory outside the source repository")
    parser.add_argument("--base-start", type=lambda value: int(value, 0), default=0x20000,
                        help="first deterministic IOP image address (default 0x20000)")
    parser.add_argument("--runtime-source", type=Path,
                        default=Path(__file__).resolve().parents[2] / "third_party" / "ps2-native-recomp" / "runtime" / "src" / "iop",
                        help="native IOP HLE source used to validate imported service ordinals")
    args = parser.parse_args(argv)
    output = args.output.resolve()
    try:
        if output.exists():
            raise LinkError(f"output directory already exists: {output}")
        paths: list[Path] = []
        for source in args.inputs:
            if source.is_dir():
                paths.extend(path for path in source.rglob("*") if path.is_file() and path.suffix.lower() == ".irx")
            else:
                paths.append(source)
        paths = sorted({path.resolve() for path in paths}, key=lambda path: str(path).casefold())
        if not paths:
            raise LinkError("no .IRX files found")
        modules = [parse_module(path) for path in paths]
        report = link_modules(modules, args.base_start, args.runtime_source.resolve())
        output.mkdir(parents=True)
        snapshot_path = output / "iop-irx-linked.bin"
        snapshot_path.write_bytes(report.pop("snapshot"))
        manifest = {
            "tool": "ps2wii-irx-link",
            "format": "PS2WIOP1",
            "snapshot": str(snapshot_path),
            "entry_roots": report.pop("entry_roots"),
            **report,
        }
        manifest_path = output / "link-report.json"
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        print(f"Linked {len(modules)} IRX modules into {RAM_BYTES} bytes of analysis IOP RAM.")
        print(f"Wrote {snapshot_path}, {len(manifest['entry_roots'])} roots, and {manifest_path}.")
        print("No Wii PPC code was generated; native HLE calls still require runtime linking, and load addresses remain unverified.")
        return 0
    except (LinkError, OSError, IrxError) as exc:
        print(f"link_irx: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
