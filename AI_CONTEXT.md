# PS2-to-Wii continuity

Updated 2026-12-16. Keep this file, [the compatibility report](COMPATIBILITY.md), [build handoff](PROJECT_HANDOFF.md) and [roadmap](ROADMAP.md) synchronized.

## Objective and constraints

Build a reusable native PowerPC converter with optional title adapters. Only translated code and reimplemented services may run. Stop and report unsupported code. Keep original images read-only and all game-derived material, test profiles and captures outside Git. Use Dolphin only to test the generated Wii DOL in an isolated profile and close that process after testing. The software is open for experimental contributions. Require evidence of native gameplay and tested controls before marking a title playable.

## Latest verified progress

- One authorized US source is under analysis, Shadow of the Colossus. No title is playable. No controls, audio, saves, graphics or performance improvements are verified.
- The existing EE translation produced 167 C++ files from the ELF and three XFF candidates. The first seven-block build showed a **return from a loaded native PPC overlay** at 0x92320704, in addition to static EE code. The new planner partitions the same 153 units into 46 blocks sharing eight banks in 17 MiB.
- The IRX linker places 11 modules and discovers 1,806 roots. A single linked image yields 44,373 strict IOP entries. Repeating the generation with 23 older captures added produced an identical instruction table. The other historical count of 130,676 included scanning zero-filled memory. Never apply a link report's roots to arbitrary snapshots.
- At 163 dispatches the EE main thread was waiting on semaphore 13 after an asynchronous FILEIO stat. The disc RPC and six LOADFILE calls had already returned. FILEIO wrote its result to IOP RAM instead of the registered EE buffer. Correcting that destination let the completion handler signal the waiting thread. The earlier report confused an initial count of one with a semaphore ID.
- The strict Wii Makefile rejects interpreter builds. Capturing a new instruction never authorizes executing it. Supply verified inputs, regenerate and rebuild. The Wii ThreadLocal implementation still has a 32-slot limit and handle reuse needs checking.
- Main CLI translations use the optional PS2WII_CATALOG file. See the README for export and validation. The catalog reloads per command. Detailed errors and secondary tools still need coverage.

## Resume here

The 44-bank diagnostic reached 2,623,981 dispatches and 122 framebuffer copies at 125 guest vertical blanks in 300 seconds. It counted primitives, but no nonuniform game picture was captured. Investigate repeated polling and the display source. Verify each new block split with its own observations. The next milestone is a recognizable game picture, followed by an interactive loop and control verification.

The Windows `build-diagnostic` run from a fresh output folder completed all eight original stages. Its DOL ran on the Wii target and returned from a loaded PPC overlay. All generated EE objects matched the earlier build. Removing the timestamp from the Wii runner gave matching hashes after forcing the affected object to recompile. Keep the GCC vector calling convention warning on the verification list.
