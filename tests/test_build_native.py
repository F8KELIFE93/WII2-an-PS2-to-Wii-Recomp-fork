from argparse import Namespace
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools import build_native as pipeline


class BuildTests(unittest.TestCase):
    def test_output_restrictions(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            for path in (pipeline.ROOT / "source-copy", base, base / "bad path", base / "bad&name"):
                with self.assertRaises(ValueError):
                    pipeline.validate_output(path)
            (base / ".git").mkdir()
            with self.assertRaisesRegex(ValueError, "outside Git"):
                pipeline.validate_output(base / "generated")

    def test_early_stop_and_isolated_strict_build(self):
        with TemporaryDirectory() as tmp:
            sdk = Path(tmp)
            for file in ("devkitPPC/bin/powerpc-eabi-g++.exe", "msys2/usr/bin/make.exe",
                         "devkitPPC/wii_rules", "test.iso", "ee.exe"):
                target = sdk / file
                target.parent.mkdir(exist_ok=True, parents=True)
                target.write_bytes(b"fixture")
            args = Namespace(iso=sdk / "test.iso", recompiler=sdk / "ee.exe", devkitpro=sdk,
                             output=sdk / "diagnostic", runtime_bin=None, slot_bytes=2 << 20, jobs=2, units_per_chunk=1)
            with patch.object(pipeline.subprocess, "run", return_value=subprocess.CompletedProcess([], 4)) as run:
                with self.assertRaisesRegex(ValueError, "modules failed"):
                    pipeline.build(args)
                self.assertEqual(run.call_count, 1)
            state = json.loads((args.output / "build-state.json").read_text())
            self.assertEqual((state["status"], state["current"], state["exit_code"]), ("stopped", "modules", 4))
            args.output = sdk / "second"
            with patch.dict("os.environ", {"PS2WII_VU_GENERATED": "stale"}), \
                    patch.object(pipeline.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as run, \
                    patch("tools.wii_probe.overlay_files", side_effect=ValueError("missing fixture index")):
                with self.assertRaisesRegex(ValueError, "missing fixture index"):
                    pipeline.build(args)
                calls = run.call_args_list
                self.assertIn("--strict-aot", calls[3].args[0])
                self.assertIn("--units-per-chunk", calls[-2].args[0])
                self.assertIn("STRICT_AOT=1", calls[-1].args[0])
                self.assertIn("CODE_OVERLAYS=1", calls[-1].args[0])
                self.assertNotIn("PS2WII_VU_GENERATED", calls[-1].kwargs["env"])
            self.assertEqual(args.iso.read_bytes(), b"fixture")
            state = json.loads((args.output / "build-state.json").read_text())
            self.assertEqual((state["current"], state["status"]), ("verify-package", "stopped"))
            self.assertFalse(state["gameplay_verified"])
