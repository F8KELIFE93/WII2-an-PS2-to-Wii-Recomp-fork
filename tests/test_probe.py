import contextlib
import io
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import zlib

from tools import wii_probe as probe


class ProbeTests(unittest.TestCase):
    def test_compare_loads_only_matches_identical_inputs_and_guest_progress(self):
        def export(path, index, frame, disc="c", short=0, dispatch=17):
            path.mkdir(exist_ok=True)
            staged = {"GAME.ISO": disc * 64, "GAME.ELF": "1" * 64, "BOOT.TXT": "2" * 64,
                      "BOOT.DOL": "3" * 64, "OVERLAYS.IDX": index * 64}
            trace = (f"activity frame={frame} dispatch={dispatch} loads={frame} code_bytes=64 reads=2 disc_bytes=45 "
                     f"short={short} last_offset=60\n").encode()
            observations = {**probe.trace_summary(trace), "overlay_layout": "d" * 64}
            (path / "runtrace.log").write_bytes(trace)
            (path / "staged.json").write_text(json.dumps(staged))
            (path / "observations.json").write_text(json.dumps(observations))

        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / "a", Path(tmp) / "b"
            export(a, "a", 32)
            export(b, "b", 32)
            point, = probe.compare_loads(a, b)["checkpoints"]
            self.assertEqual((point["guest_vblanks"], point["after_bytes"]), (32, 64))
            export(b, "b", 32, dispatch=18)
            with self.assertRaisesRegex(ValueError, "vertical blank 32, dispatches 17 vs 18"):
                probe.compare_loads(a, b)
            export(a, "a", 32, short=1)
            export(b, "b", 32, short=1)
            with self.assertRaisesRegex(ValueError, "short reads in both runs"):
                probe.compare_loads(a, b)
            export(a, "a", 32)
            for index, frame, disc, short in (("a", 32, "c", 0), ("b", 16, "c", 0),
                                              ("b", 32, "4", 0), ("b", 32, "c", 1)):
                export(b, index, frame, disc, short)
                with self.assertRaises(ValueError):
                    probe.compare_loads(a, b)
            (b / "runtrace.log").write_bytes(b"modified")
            with self.assertRaisesRegex(ValueError, "Trace does not match"):
                probe.compare_loads(a, b)

    def test_activity_keeps_thread_windows_separate_and_large_counts_intact(self):
        start = b"activity frame=16 dispatch=10 loads=1 code_bytes=4 reads=0 disc_bytes=0 short=0 last_offset=0\n"
        end = (b"activity frame=32 dispatch=100 loads=4098 code_bytes=4294970368 reads=4098 "
               b"disc_bytes=4294969347 short=1 last_offset=0\n")
        thread = b"ee_thread frame=32 id=4 entries=68 pc=00000020 status=4 wait=2 object=17\n"
        trace = thread + start + thread + end + b"guest_watch\n" + thread + thread[:-3]
        a, b = probe.trace_summary(trace)["activity_samples"]
        self.assertIsNone(a["last_offset"])
        self.assertEqual(a["threads"], [])
        self.assertEqual(b["overlay_bytes"], 4294970368)
        self.assertEqual(b["disc_bytes"], 4294969347)
        self.assertEqual(b["short_reads"], 1)
        self.assertEqual(b["last_offset"], 0)
        self.assertEqual(b["threads"], [{"id": 4, "entries": 68, "pc": "0x00000020",
                                         "state": "waiting", "wait": "semaphore", "object": 17}])
        self.assertEqual(probe.trace_summary(end[:-2])["activity_samples"], [])

    def test_execution_windows_must_pair_across_interleaved_output(self):
        sample = (b"ee_sample dispatch=131071 frame=14 pc=00101008 module=test module offset=00001008 "
                  b"ra=00101234 thread=4 reason=budget budget=-3 time=500 next=5 due_in=45\n")
        counts = (b"ee_waits dispatch=131071 switches=4 waits=3 blocked=1 signals=2 wakes=0 polls=2 misses=1 "
                  b"last_block=4/17/00101234 last_wake=0/0/00000000\n")
        summary = probe.trace_summary(counts + sample + b"guest_watch\n" + counts + counts + sample)
        window, = summary["execution_windows"]
        self.assertEqual(window["offset"], "0x00001008")
        self.assertEqual(window["next_event"], {"id": 5, "due_in": 45})
        self.assertEqual(window["last_block"], {"thread": 4, "semaphore": 17, "ra": "0x00101234"})
        self.assertIsNone(window["last_wake"])
        self.assertEqual(window["budget"], -3)
        self.assertEqual(probe.trace_summary(sample + counts.replace(b"131071", b"262142"))["execution_windows"], [])
        self.assertEqual(probe.trace_summary(sample + counts[:-2])["execution_windows"], [])

    def test_draw_samples_keep_display_separate_and_drop_stale_targets(self):
        line = (b"gs_sample copy=3 draws=1 textured=0 last_type=6 target=3 target_psm=0 "
                b"mask=FF000000 circuit=2 display=0 display_psm=1\n")
        drawn, idle = probe.trace_summary(line + line.replace(b"draws=1", b"draws=0"))["draw_samples"]
        self.assertEqual(drawn["last_draw"]["page"], 3)
        self.assertEqual(drawn["display"], {"circuit": 2, "page": 0, "format": 1})
        self.assertIsNone(idle["last_draw"])
        self.assertEqual(probe.trace_summary(line[:-3])["draw_samples"], [])

    def test_last_complete_trace_survives_interruption(self):
        entries = {"runtrace.log": (5, 0, False), "runtrace.bak": (6, 0, False)}
        def snapshot(n):
            return f"checkpoint_begin {n}\ntext\ncheckpoint_end {n}\n".encode()
        files = {5: snapshot(13), 6: snapshot(12)}
        def read(first, size):
            if files[first] is None:
                raise ValueError("damaged chain")
            return files[first]
        self.assertEqual(probe.latest_trace(entries, read), (13, "runtrace.log", snapshot(13)))
        for partial in (b"", None, b"checkpoint_begin 13\ntext\n", snapshot(13)[:-1],
                        b"checkpoint_begin 13\ntext\ncheckpoint_end 9\n"):
            files[5] = partial
            self.assertEqual(probe.latest_trace(entries, read), (12, "runtrace.bak", snapshot(12)))
        files[6] = b""
        with self.assertRaisesRegex(ValueError, "No completed"):
            probe.latest_trace(entries, read)
        del entries["runtrace.bak"]
        files[5] = b"checkpoint_be"
        with self.assertRaisesRegex(ValueError, "No completed"):
            probe.latest_trace(entries, read)
        files[5] = b"legacy\n"
        self.assertEqual(probe.latest_trace(entries, read)[0], 0)

    def test_reuse_profile_is_separate_from_evictions(self):
        summary = probe.trace_summary(b"overlay_caller_restored\noverlay_totals references=65 reads=3\n"
                                      b"overlay_pair 10 9 30\noverlay_pair 9 8 4\noverlay_pair 9 ")
        self.assertEqual(summary["overlay_reads"], 3)
        self.assertEqual(summary["overlay_references"], 65)
        self.assertEqual(summary["overlay_reuse_pairs"], [[10, 9, 30], [9, 8, 4]])
        self.assertTrue(summary["overlay_caller_restored"])
        self.assertEqual(summary["overlay_evictions"], [])

    def test_display_request_alone_is_not_a_frame(self):
        summary = probe.trace_summary(b"vector_call_masks_passed\ndisplay_sample copy=16 primitives=27 rgb=000000\n")
        self.assertTrue(summary["vector_call_masks_passed"])
        self.assertEqual(summary["display_sample"], {"copy": 16, "primitives": 27, "first_rgb": "000000"})
        self.assertNotIn("source_picture", summary)
        summary = probe.trace_summary(b"first_display_request_consumed\n")
        self.assertTrue(summary["display_request_consumed"])
        self.assertFalse(summary["framebuffer_copy_observed"])
        summary = probe.trace_summary(b"first_framebuffer_copy vblank=2 width=640 height=480\n")
        self.assertTrue(summary["framebuffer_copy_observed"])

    def test_bitmap_integrity_and_uniform_color(self):
        data = bytearray(54 + 16)
        data[:2] = b"BM"
        struct.pack_into("<I4xIIIIHHI", data, 2, len(data), 54, 40, 2, 2, 1, 24, 0)
        data[-1] = 255  # Padding does not make a solid image non-uniform.
        self.assertFalse(probe.picture_info(data)["nonuniform"])
        data[54] = 127
        self.assertTrue(probe.picture_info(data)["nonuniform"])
        with self.assertRaises(ValueError):
            probe.picture_info(data[:-1])

    def test_eviction_samples_exclude_empty_banks(self):
        summary = probe.trace_summary(
            b"overlay_load n=1 index=3 offset=00000000 bytes=2048 depth=1 evicted=-1\n"
            b"overlay_load n=2 index=4 offset=00000000 bytes=4096 depth=2 evicted=3\n"
            b"overlay_load n=3 index=3 offset=00000000 bytes=2048 depth=1 evicted=4\n")
        self.assertEqual(summary["overlay_load_samples"], [3, 4, 3])
        self.assertEqual(summary["overlay_evictions"], [[4, 3], [3, 4]])

    def test_summary_distinguishes_timing_from_presentations(self):
        trace = (b"boot_complete\noverlay_return module=TEST\n"
                 b"guest_watch frame=15000 pc=00001010 dispatch=100 rendered=0\n"
                 b"guest_stop missing native implementation\nguest_watch frame=15")
        observed = probe.trace_summary(trace)
        self.assertTrue(observed["overlay_return_observed"])
        self.assertEqual(observed["last_sample"]["presentations"], 0)
        self.assertEqual(observed["last_sample"]["guest_vblanks"], 15000)
        self.assertEqual(len(observed["stop_reports"]), 1)
        self.assertIsNone(probe.trace_summary(b"boot_complete\n")["last_sample"])

    def test_reject_inconsistent_overlay(self):
        with tempfile.TemporaryDirectory() as tmp:
            build = Path(tmp)
            folder = build / "ps2wii-overlays"
            (folder / "overlays").mkdir(parents=True)
            bank = folder / "overlays" / "code.bin"
            bank.write_bytes(b"bank")
            index = struct.pack(">4s5I", b"P2WI", 1, 0x922E0000, 17 << 20, 1, 1)
            index += struct.pack(">64s4I96s", b"x", 0, 4, 4, zlib.crc32(b"bank"), b"overlays/code.bin")
            unit = struct.pack(">64sIII", b"x", 1, 0, 0)
            for invalid in (bytes(76), struct.pack(">64sIII", b"x", 1, 0, 1),
                            struct.pack(">64sIII", b"x", 1, 0, 4)):
                (folder / "overlays.idx").write_bytes(index + invalid)
                with self.assertRaises(ValueError):
                    probe.overlay_files(build)
            (folder / "overlays.idx").write_bytes(index[:20] + struct.pack(">I", 2) + index[24:] + unit * 2)
            with self.assertRaisesRegex(ValueError, "Duplicate overlay unit"):
                probe.overlay_files(build)
            (folder / "overlays.idx").write_bytes(index + unit)
            self.assertEqual(probe.overlay_files(build)[1]["overlays/code.bin"], bank)
            v2 = index[:4] + struct.pack(">I", 2) + index[8:]
            for offset in [1, 17 << 20]:
                (folder / "overlays.idx").write_bytes(v2 + struct.pack(">I", offset) + unit)
                with self.assertRaisesRegex(ValueError, "reserved Wii memory"):
                    probe.overlay_files(build)
            (folder / "overlays.idx").write_bytes(v2 + struct.pack(">I", 2 << 20) + unit)
            self.assertEqual(probe.overlay_files(build)[1]["overlays/code.bin"], bank)
            padded = v2[:96] + struct.pack(">I", 128) + v2[100:] + struct.pack(">I", 2 << 20) + unit
            self.assertEqual(probe.index_dimensions(padded), (probe.index_layout(index + unit), [128]))
            bank.write_bytes(b"fail")
            with self.assertRaisesRegex(ValueError, "does not match"):
                probe.overlay_files(build)

    def test_stale_trace_prevents_launch(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(probe.subprocess, "Popen") as launch:
            base = Path(tmp)
            nonce = bytes(16)
            (base / "disc.json").write_text(json.dumps({"nonce": nonce.hex()}))
            (base / "ps2wii-overlay-aot-probe.dol").write_bytes(b"fixture")
            (base / "staged.json").write_text(json.dumps({"BOOT.DOL": probe.hashlib.sha256(b"fixture").hexdigest()}))
            with (base / "sd.raw").open("wb") as card:
                card.seek(2 * probe.SECTOR)
                card.write(probe.STAMP + nonce)
                card.seek(probe.position(4))
                card.write(probe.short_entry("RUNTRACELOG", 7, 4))
            with self.assertRaisesRegex(ValueError, "Existing run trace"):
                probe.run(base, base, base / "unused", 1)
            launch.assert_not_called()

    def test_fragmented_trace(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            with (base / "sd.raw").open("wb") as card:
                card.seek(probe.RESERVED * probe.SECTOR)
                card.write(struct.pack("<9I", 0, 0, probe.EOC, probe.EOC, probe.EOC,
                                       8, 0, 0, probe.EOC))
                for cluster, alias, start in [(2, "APPS       ", 3), (3, "PS2WII     ", 4)]:
                    card.seek(probe.position(cluster))
                    card.write(probe.short_entry(alias, start))
                card.seek(probe.position(4))
                card.write(probe.short_entry("RUNTRACELOG", 5, probe.CLUSTER + 3))
                card.write(probe.short_entry("FIRST   BMP", 5, 3 * probe.CLUSTER))
                card.seek(probe.position(5))
                card.write(b"x" * probe.CLUSTER)
                card.seek(probe.position(8))
                card.write(b"end".ljust(probe.CLUSTER, b"\0"))
            with contextlib.redirect_stdout(io.StringIO()) as captured:
                probe.inspect(base, None)
            self.assertEqual(captured.getvalue(), "x" * probe.CLUSTER + "end\n")
            with contextlib.redirect_stdout(io.StringIO()) as captured:
                probe.inspect(base, None, summary_only=True)
            self.assertIn("Truncated", json.loads(captured.getvalue())["picture_error"])

    def test_nested_vu_capture(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            name = "1234567890abcdef_0008.bin"
            payload = bytes(range(256)) * 64
            (base / "staged.json").write_text("{}")
            with (base / "sd.raw").open("wb") as card:
                card.seek(probe.RESERVED * probe.SECTOR)
                card.write(struct.pack("<10I", 0, 0, *([probe.EOC] * 6), 9, probe.EOC))
                for cluster, alias, start in [(2, "APPS       ", 3), (3, "PS2WII     ", 4)]:
                    card.seek(probe.position(cluster))
                    card.write(probe.short_entry(alias, start))
                card.seek(probe.position(4))
                card.write(probe.short_entry("RUNTRACELOG", 5, 5))
                card.write(probe.long_name("vu-recordings", "VU-REC~1   "))
                card.write(probe.short_entry("VU-REC~1   ", 6))
                card.seek(probe.position(5))
                card.write(b"trace")
                card.seek(probe.position(6))
                card.write(probe.long_name("vu1-recordings", "VU1-RE~1   "))
                card.write(probe.short_entry("VU1-RE~1   ", 7))
                card.seek(probe.position(7))
                card.write(probe.long_name(name, "CAPTUR~1BIN"))
                card.write(probe.short_entry("CAPTUR~1BIN", 8, len(payload)))
                card.seek(probe.position(8))
                card.write(payload)
            out = base / "export"
            with contextlib.redirect_stdout(io.StringIO()):
                probe.inspect(base, out)
            self.assertEqual((out / "vu-recordings" / "vu1-recordings" / name).read_bytes(), payload)
