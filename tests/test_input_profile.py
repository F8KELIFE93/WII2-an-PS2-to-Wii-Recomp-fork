import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools.input_profile import compile_profile
from tools.wii_probe import input_observation


class InputTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "input.json"

    def compile(self, **options):
        self.path.write_text(json.dumps({"boot": "X", **options}), encoding="utf-8")
        return compile_profile(self.path, "X")

    def test_wii_packet_layout(self):
        self.assertEqual(self.compile(), b"P2C1\0\0\x10\0" + bytes(10) + bytes(range(16)) + b"X")
        gyro = {"horizontal": {"axis": "z", "center": 8192, "span": -512},
                "vertical": {"axis": "x", "center": -1, "span": 256}}
        data = self.compile(primary="remote", aim="motion_plus", gyro=gyro, balance_board="left_stick",
                            zapper_trigger="r1", buttons={"cross": "r2", "circle": "off"})
        self.assertEqual(data, b"P2C1" + bytes.fromhex("01 02 05 01 02 2000 fe00 00 ffff 0100 07 10")
                         + bytes(range(2, 16)) + b"X")

    def test_reject_wrong_title_bad_bindings_and_incomplete_calibration(self):
        axis = {"axis": "x", "center": 0, "span": 128}
        for config in ({"boot": "different"}, {"aim": "unknown"}, {"button": {}},
                       {"buttons": {"cross": 2}}, {"buttons": {"missing": "cross"}},
                       {"aim": "ir", "primary": "gamecube"}, {"gyro": {}}, {"aim": "motion_plus"},
                       {"aim": "motion_plus", "gyro": {"horizontal": axis, "vertical": axis}},
                       *({"aim": "motion_plus", "gyro": {"horizontal": axis,
                          "vertical": {**axis, "axis": "y", "span": span}}} for span in (False, 0, 65536, 1.5))):
            with self.subTest(config=config), self.assertRaises(ValueError):
                self.compile(**config)
        self.path.write_text('{"boot":"X","boot":"X"}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            compile_profile(self.path, "X")

    def test_profile_loading_separate_from_sensor_observations(self):
        line = "input_profile_v1 loaded=1 primary=0 aim=1 trigger=16 board=0 seen="
        self.assertEqual(input_observation([line + "00"])["signals_seen"], [])
        self.assertEqual(input_observation([line + "15"])["signals_seen"], ["remote", "ir", "balance_board"])
        self.assertIsNone(input_observation([line]))
