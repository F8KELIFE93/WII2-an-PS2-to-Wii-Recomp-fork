import struct
import unittest

from tools.xff_trace import correlate, read_xff, select_sample


def fixture():
    data = bytearray(0x300)

    def put(pos, *words):
        struct.pack_into("<" + "I" * len(words), data, pos, *words)

    link = 0x40010000
    data[:4] = b"xff2"
    put(0x14, len(data))
    put(0x24, 3, link + 0x100, link + 0x140, link + 0x60)
    put(0x38, 1, link + 0x160, 3, link + 0xC0, link + 0xD0)
    put(0x80, 0, link + 0x200, 0x80, 0, 1, 0, 0, 0x200)
    put(0xA0, 0, 0, 16, 0, 3)
    put(0xC0, 0, 1, 7)
    data[0xD0:0xDF] = b"\0.text\0.strtab\0"
    put(0x110, 1, 0x40, 8, 0x10002)
    put(0x120, 8, 0, 0, 2)
    data[0x140:0x150] = b"\0worker\0pause\0\0\0"
    put(0x160, 9, 2, 1, 0, 0, 0x180)
    put(0x180, 0x10, 0x204, 0x18, 0x204)
    put(0x210, 3 << 26)
    put(0x218, 2 << 26)
    return data


class TraceTests(unittest.TestCase):
    def setUp(self):
        self.threads = [{"id": 2, "entry": "0x4200", "ra": "0x4218"},
                        {"id": 7, "entry": "0x4240"}]

    def test_call_and_independent_entry(self):
        module = read_xff(fixture())
        self.assertEqual(module[3], {0x210: "pause"})
        matches = list(correlate(module, self.threads, 2, "pause"))
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["candidate_base"], "0x4000")
        self.assertEqual(matches[0]["other_entries"], {7: ["worker"]})
        self.assertFalse(list(correlate(module, self.threads[:1], 2, "pause")))
        self.assertFalse(list(correlate(module, self.threads, 2, "other")))
        self.threads[1]["entry"] = "0x4244"
        self.assertFalse(list(correlate(module, self.threads, 2, "pause")))

    def test_ambiguous_bases_are_preserved(self):
        module = (0x200, 0x280, {0x240: ["a"], 0x248: ["b"]},
                  {0x210: "pause", 0x218: "pause"})
        matches = list(correlate(module, self.threads, 2, "pause"))
        self.assertEqual([m["candidate_base"] for m in matches], ["0x4000", "0x3ff8"])

    def test_snapshot_reports_independent_runtime_evidence(self):
        threads = [dict(t, entry_base="0x4000", ra_base="0x0",
                        registers=["0x0"] * 31 + [t.get("ra", "0x0")]) for t in self.threads]
        observations = {"activity_samples": [{"guest_vblanks": 32, "threads": []}],
                        "ee_snapshots": {"ee000016.bin": {"threads": threads}}}
        self.assertEqual(select_sample(observations, None)["guest_vblanks"], 32)
        with self.assertRaises(ValueError):
            select_sample(observations, 48)
        for observed, expected in (("0x0", None), ("0x5000", False), ("0x4000", True)):
            threads[0]["ra_base"] = observed
            sample = select_sample(observations, 16)
            result, = correlate(read_xff(fixture()), sample["threads"], 2, "pause")
            self.assertTrue(result["entry_base_matches"])
            self.assertIs(result["ra_base_matches"], expected)

    def test_no_inference_from_bad_samples(self):
        module = read_xff(fixture())
        for threads in ([], self.threads * 2, [{"id": 2, "entry": "0x4200", "ra": "0x4219"}]):
            with self.assertRaises(ValueError):
                list(correlate(module, threads, 2, "pause"))

    def test_invalid_tables(self):
        for field in (0, 0x14, 0x24, 0x2C, 0x44, 0x84, 0x110, 0x174, 0x180, 0x184):
            with self.subTest(field=field), self.assertRaises(ValueError):
                data = fixture()
                struct.pack_into("<I", data, field, 0xFFFFFF04)
                read_xff(data)
