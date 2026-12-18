# Contributing

Contributions to the converter software are welcome. Start with a focused issue or pull request describing the code path, format, or Wii service being changed and the evidence used to check it.

The project is **vibe coded**. We welcome fully human-written code, AI-assisted work and a mix of both. Using AI is optional. Whichever tools you use, explain the change, review the code you submit and say which checks you ran and what remains unverified.

The [glossary](GLOSSARY.md) explains our terminology. When introducing a term in public documentation, add a short definition using the spelling people will see in the tool or report.

## Project rules

- Keep the shared converter reusable. Put confirmed title-specific behavior in explicit adapters or profiles.
- The final game execution path must use translated Wii PowerPC code. Do not add a PS2 interpreter or emulator as a conversion fallback.
- Do not commit game images, BIOS, NAND, extracted game data, generated game-specific C++ or binaries, save files, screenshots, or logs containing proprietary data.
- Keep user-provided inputs and conversion outputs outside the repository.
- Preserve third-party notices and identify new dependencies and their licenses.
- Distinguish static translation, successful compilation, Wii-target boot, and playable conversion. Report exactly what was checked.
- Do not claim graphics or frame-rate improvements without measurements.
- Converter interface text must be localizable. Do not place translations or game-provided text in conversion inputs or generated game data.

## Changes and checks

Run `python -m tools.check --cxx g++` to run the same synthetic checks as GitHub Actions. Substitute `clang++` for GCC if needed. The command runs the Python suite, builds and executes the standalone C++20 tests with assertions enabled, and checks an English catalog round trip. It prints a short summary on success and the failed command's output on error. No Wii SDK or game files are needed. Keep all private tests and their outputs off GitHub.

Run `python -m unittest discover -s tests -v` from the repository root with Python 3.10 or newer. These tests use synthetic data. You can work on the parser, placement logic, probe validation or interface translations without supplying a game. See [the build handoff](PROJECT_HANDOFF.md) for native diagnostics.

For a Wii-side report, include the toolchain versions, the step that failed, the last diagnostic counters and a minimal reproduction. Keep raw logs, traces, memory snapshots, media, generated code, exact disc data and personal paths on your own computer. Review attachments before posting.

Keep changes narrow and document the relevant commands and results. Synthetic fixtures should be used where practical for instruction and file-format behavior. If a check depends on proprietary input, describe the fixture structure and expected result without committing that input or its extracted contents.

By submitting a contribution, you agree that your original project changes may be distributed under the MIT License in the repository. Existing third-party material remains under its own license.
