"""Run the public synthetic checks without any game or Wii SDK inputs."""

import argparse
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def converter_checks(run):
    report = run(sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v")
    lines = report.splitlines()
    counts = [line for line in lines if line.startswith(b"Ran ")]
    if not counts or counts[-1].startswith(b"Ran 0 "):
        raise SystemExit("No Python tests reported")
    for line in lines:
        if line.startswith(b"test_"):
            print(line.decode("utf-8", "replace"))
    print(counts[-1].decode("ascii"), flush=True)


def generated_iop(run, temp):
    # Original R3000 fixture for the project's strict IOP translator.
    # BEQ, delay slot, fall-through, JR and its delay slot.
    ram = bytearray(2 << 20)
    struct.pack_into("<5I", ram, 0x1000, 0x10200002, 0x2402FFFD, 0x24420007, 0x03E00008, 0x2400002A)
    snapshot = temp / "fixture.bin"
    snapshot.write_bytes(b"PS2WIOP1" + struct.pack("<III", 1, 0x1000, len(ram)) + ram)
    out = temp / "generated"
    run(sys.executable, "-m", "tools.ioprecomp.ioprecomp", "--strict-aot", "--max-instructions", "5",
        snapshot, out)
    if not (out / "ioprecomp.strict-aot").is_file():
        raise SystemExit("Strict IOP generation did not complete")
    return sorted(out.glob("iop_*.cpp"))


def runtime_checks(run, temp, cxx):
    sources = sorted((ROOT / "tests").glob("*.cpp"))
    if ROOT / "tests/iop_execution.cpp" not in sources:
        raise SystemExit("Missing execution test for translated IOP code")
    native = ROOT / "third_party/ps2-native-recomp/runtime"
    for source in sources:
        print(f"Compile and run {source.name}", flush=True)
        binary = temp / (source.stem + (".exe" if os.name == "nt" else ""))
        extra = []
        if source.stem == "iop_execution":
            extra = ["-I", native / "include", "-I", native / "src", *generated_iop(run, temp)]
        run(cxx, "-std=c++20", "-UNDEBUG", "-I", "wii-runner/include",
            "-I", "wii-input/include", source, *extra, "-o", binary)
        run(binary)
    print(f"Passed {len(sources)} C++ programs", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cxx", default="c++", help="host C++20 compiler (Clang or GCC)")
    parser.add_argument("--suite", choices=("all", "converter", "runtime"), default="all",
                        help="run the converter checks, the compiled runtime checks, or both")
    args = parser.parse_args()
    # The diagnostic pipeline requires even synthetic build outputs outside Git.
    with tempfile.TemporaryDirectory(prefix="ps2wii-synthetic-") as directory:
        temp = Path(directory)
        env = dict(os.environ, TMP=directory, TEMP=directory, TMPDIR=directory)
        env.pop("PS2WII_CATALOG", None)

        def run(*command):
            result = subprocess.run(command, cwd=ROOT, env=env, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT)
            if result.returncode:
                sys.stderr.buffer.write(result.stdout)
                raise SystemExit(f"Failed with exit code {result.returncode}: {command}")
            return result.stdout

        if args.suite in ("converter", "all"):
            converter_checks(run)
        if args.suite in ("runtime", "all"):
            runtime_checks(run, temp, args.cxx)


if __name__ == "__main__":
    main()
