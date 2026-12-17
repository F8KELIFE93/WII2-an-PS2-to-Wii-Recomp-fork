import json
from itertools import combinations
from pathlib import Path
import struct
import tempfile
import unittest

from ps2wii import (DiscError, assign_overlay_banks, group_hot_units, overlay_bank_layout,
                    overlay_layout_hash, overlay_observations)
from tools.wii_probe import index_layout


class BankTests(unittest.TestCase):
    def test_density_placement_respects_both_conflict_scores(self):
        keys = [("m", i) for i in range(4)]

        def place(capacity, pages, counts):
            chunks = {k: [{"estimated_overlay_bytes": n * 65536 - 32768}] for k, n in zip(keys, pages)}
            conflicts = {k: {} for k in keys}
            for (a, b), weight in zip(combinations(keys, 2), counts):
                conflicts[a][b] = conflicts[b][a] = weight
            args = ({}, capacity * 65536, max(pages) * 65536, {}, conflicts)
            widths, layout = overlay_bank_layout(chunks, *args)
            self.assertEqual(overlay_bank_layout(dict(reversed(list(chunks.items()))), *args), (widths, layout))
            self.assertLessEqual(sum(widths), capacity * 65536)
            for k, n in zip(keys, pages):
                self.assertGreaterEqual(widths[layout[k]], n * 65536)
            return [(i, j) for i, j in combinations(range(4), 2) if layout[keys[i]] == layout[keys[j]]]

        # Size-aware ordering halves both penalties from 4 and 28 to 2 and 14.
        self.assertEqual(place(8, [3, 5, 3, 3], [1, 2, 5, 5, 2, 1]), [(0, 1), (2, 3)])
        # Sharing 1 and 3 saves a conflict but increases the weighted cost from 6 to 7.
        self.assertEqual(place(9, [1, 5, 2, 2], [5, 2, 5, 12, 1, 12]), [(0, 2)])

    def test_grouping_preserves_module_boundaries_and_size_limit(self):
        groups = {"a": [{"id": i, "estimated_overlay_bytes": 4} for i in range(3)],
                  "b": [{"id": 0, "estimated_overlay_bytes": 4}]}
        layout = {(name, u["id"]): [u["id"]] for name, units in groups.items() for u in units}
        data = {"overlay_layout": overlay_layout_hash(layout), "overlay_load_samples": [0, 1, 2, 3],
                "overlay_reuse_pairs": [[0, 1, 100], [1, 2, 80], [0, 2, 25], [1, 3, 200]]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "observations.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            blocks, hint = group_hot_units(groups, [path], 8, 50)
            self.assertEqual([b["estimated_bytes"] for b in blocks], [8, 4, 4])
            self.assertEqual([u["id"] for u in blocks[0]["units"]], [0, 1])
            self.assertEqual(hint["overlay_reuse_pairs"], [[0, 1, 80], [0, 2, 200]])
            remapped = {(c["module"], c["index"]): c["units"] for c in blocks}
            with self.assertRaisesRegex(DiscError, "does not match"):
                overlay_observations(remapped, [path])
            path.write_text(json.dumps(hint), encoding="utf-8")
            self.assertEqual(len(overlay_observations(remapped, [path])[0]), 3)

    def test_unequal_banks_keep_hot_smaller_chunks_in_memory(self):
        chunks = {("m", i): [{"estimated_overlay_bytes": (1+i) << 20}] for i in range(4)}
        conflicts = {key: {other: 4 for other in chunks if key != other} for key in chunks}
        sizes, banks = overlay_bank_layout(chunks, {}, 12 << 20, 4 << 20, {}, conflicts)
        self.assertEqual(len(set(banks.values())), 4)
        self.assertLessEqual(sum(sizes), 12 << 20)
        for key, units in chunks.items():
            self.assertEqual(sizes[banks[key]] % 32, 0)
            self.assertGreaterEqual(sizes[banks[key]], units[0]["estimated_overlay_bytes"] + 32768)
        no_profile, _ = overlay_bank_layout(chunks, {}, 12 << 20, 4 << 20, {}, {})
        self.assertEqual(no_profile, [6 << 20, 6 << 20])
        reverse = dict(reversed(list(chunks.items())))
        self.assertEqual(overlay_bank_layout(reverse, {}, 12 << 20, 4 << 20, {}, conflicts), (sizes, banks))

    def test_linked_sizes_reduce_padding_only_for_matching_profiles(self):
        chunks = {("m", i): [{"id": i, "estimated_overlay_bytes": 40000}] for i in range(3)}
        data = {"overlay_layout": overlay_layout_hash({k: [k[1]] for k in chunks}),
                "overlay_load_samples": [], "overlay_memory_bytes": [40000, 40500, 40200],
                "overlay_reuse_pairs": [[0, 1, 10], [0, 2, 20], [1, 2, 10]]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "observations.json"
            path.write_text(json.dumps(data))
            sizes = {}
            weights, pairs = overlay_observations(chunks, [path], sizes)
            self.assertEqual(sizes["m", 1], 40500)
            data["overlay_memory_bytes"] = [40800, 40000, 41000]
            path.write_text(json.dumps(data))
            overlay_observations(chunks, [path], sizes)
            self.assertEqual(list(sizes.values()), [40800, 40500, 41000])
            args = chunks, {}, 2 << 16, 1 << 16, weights, pairs
            self.assertEqual(len(overlay_bank_layout(*args)[0]), 1)
            widths, layout = overlay_bank_layout(*args, sizes)
            self.assertEqual(len(set(layout.values())), 3)
            self.assertLessEqual(sum(widths), 2 << 16)
            for key in chunks:
                self.assertGreaterEqual(widths[layout[key]], sizes[key] + 1024)
                self.assertEqual(widths[layout[key]] % 32, 0)
            for bad in (None, [], [0, 4, 4], [True, 4, 4], [4, 4, 1 << 32]):
                data["overlay_memory_bytes"] = bad
                path.write_text(json.dumps(data))
                with self.assertRaisesRegex(DiscError, "Invalid linked overlay sizes"):
                    overlay_observations(chunks, [path], {})

    def test_weighted_reuse_outlives_sample_ring(self):
        chunks = {("m", i): [{"id": i}] for i in range(3)}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "observations.json"
            data = {"overlay_layout": overlay_layout_hash({key: [key[1]] for key in chunks}),
                    "overlay_load_samples": [], "overlay_reuse_pairs": [[1, 2, 70], [1, 0, 30], [0, 2, 2]]}
            path.write_text(json.dumps(data), encoding="utf-8")
            weights, conflicts = overlay_observations(chunks, [path])
            self.assertEqual(conflicts["m", 2]["m", 1], 70)
            _, placement = assign_overlay_banks(chunks, {}, 17 << 20, 8 << 20, weights, conflicts)
            self.assertEqual(placement["m", 0], placement["m", 2])
            self.assertNotEqual(placement["m", 0], placement["m", 1])
            for bad in ([1, 1, 1], [0, 2, True], [0, 1, -1], [1, 0, 1 << 32], [3, 1, 3], [1, 2]):
                data["overlay_reuse_pairs"] = [bad]
                path.write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaisesRegex(DiscError, "Invalid overlay reuse pair"):
                    overlay_observations(chunks, [path])

    def test_frequent_calls_prefer_different_banks(self):
        chunks = [("module", i) for i in range(3)]
        edges = {"module:0->module:1": 15, "module:1->module:2": 13, "module:0->module:2": 1}
        stride, banks = assign_overlay_banks(chunks, edges, 17 << 20, 8 << 20)
        self.assertEqual(stride * 2, 17 << 20)
        self.assertEqual(banks[chunks[0]], banks[chunks[2]])
        self.assertNotEqual(banks[chunks[0]], banks[chunks[1]])
        self.assertEqual((stride, banks), assign_overlay_banks(chunks[::-1], edges, 17 << 20, 8 << 20))

    def test_all_banks_fit(self):
        chunks = [("module", i) for i in range(50)]
        for plan, count in [(2, 8), (16, 1)]:
            stride, banks = assign_overlay_banks(chunks, {}, 17 << 20, plan << 20)
            self.assertEqual(stride % 65536, 0)
            self.assertEqual(len(set(banks.values())), count)
            self.assertLessEqual((max(banks.values()) + 1) * stride, 17 << 20)

    def test_reject_missing_target(self):
        with self.assertRaises(DiscError):
            assign_overlay_banks([("a", 0)], {"a:0->b:1": 1}, 17 << 20, 2 << 20)

    def test_profile_spreads_indirect_calls_and_rejects_stale_plans(self):
        chunks = {("m", i): [{"id": i + 1}] for i in range(16)}
        index = struct.pack(">4s5I", b"P2WI", 2, 0x922E0000, 17 << 20, 16, 16)
        index += b"".join(struct.pack(">64s4I96sI", b"m", i, 4, 4, 0, b"block", 0) for i in range(16))
        index += b"".join(struct.pack(">64sIII", b"m", i + 1, i, 0) for i in range(16))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "observations.json"
            data = {"overlay_layout": index_layout(index), "overlay_load_samples": [0, 8, 0, 8]}
            path.write_text(json.dumps(data), encoding="utf-8")
            weights, conflicts = overlay_observations(chunks, [path])
            self.assertFalse(conflicts)
            self.assertEqual(weights, {("m", 0): 2, ("m", 8): 2})
            path.write_text(json.dumps({**data, "overlay_profile_disabled": True}), encoding="utf-8")
            with self.assertRaisesRegex(DiscError, "profiling was disabled"):
                overlay_observations(chunks, [path])
            _, banks = assign_overlay_banks(chunks, {}, 17 << 20, 2 << 20, weights)
            self.assertNotEqual(banks["m", 0], banks["m", 8])
            data["overlay_load_samples"] = [0, 1, 2]
            data["overlay_evictions"] = [[2, 0], [0, 2]]
            path.write_text(json.dumps(data), encoding="utf-8")
            weights, conflicts = overlay_observations(chunks, [path])
            self.assertEqual(conflicts["m", 0]["m", 2], 2)
            _, banks = assign_overlay_banks(chunks, {}, 17 << 20, 8 << 20, weights, conflicts)
            self.assertNotEqual(banks["m", 0], banks["m", 2])
            data["overlay_evictions"] = [[1, 1]]
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaisesRegex(DiscError, "Invalid overlay eviction"):
                overlay_observations(chunks, [path])
            data["overlay_load_samples"] = [-1]
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaisesRegex(DiscError, "Invalid overlay index"):
                overlay_observations(chunks, [path])
            chunks["m", 0][0]["id"] = 100
            with self.assertRaisesRegex(DiscError, "does not match"):
                overlay_observations(chunks, [path])
