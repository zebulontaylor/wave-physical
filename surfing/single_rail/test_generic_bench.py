"""Check benchmark port packing, held-out inputs and matched energy offline."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from surfing.single_rail import generic_bench as bench, generic_frontend, generic_vectors


def interface(top):
    fields = bench.reference.MANIFEST[top]
    ports = {}
    for direction in ("input", "output"):
        for name, width in fields[direction + "s"].items():
            ports[name] = dict(direction=direction, bits=list(range(width)))
    return dict(generic_frontend.interface(top, {"ports": ports}), unused_inputs=[])


class BenchmarkTest(unittest.TestCase):
    def test_kernel_packing(self):
        for top in bench.TOPS:
            bench._ports(top, interface(top))
        self.assertEqual(bench._expected("dot4", 0xffffffff), 900)
        self.assertEqual(bench._expected("mul8", 0xffff), 65025)
        self.assertEqual(bench._expected("add16", 0xffffffff), 131070)
        self.assertEqual(bench._expected("popcount16", 0xffff), 16)
        self.assertEqual(bench._expected("sum8", 0xffffffff), 120)
        wrong = interface("dot4")
        wrong["ports"][0]["bits"].reverse()
        with self.assertRaisesRegex(ValueError, "inputs differ"):
            bench._ports("dot4", wrong)

    def test_p30_burst_boundaries_and_independence(self):
        baseline, vectors = bench.p30()
        self.assertEqual([len(rows) for rows in vectors.values()], [8, 12, 6, 6, 12, 12, 12])
        self.assertEqual(vectors["directed"][1], vectors["directed"][2])
        self.assertEqual(baseline["schedule"]["period_ps"] * 105 // 100, 1281)
        words = {word for rows in vectors.values() for word, _ in rows}
        generic = generic_vectors.word_bursts(32)
        self.assertFalse(words.intersection(generic["holdout"]))
        self.assertFalse({word for word, _ in vectors["fresh"]}.intersection(
            word for rows in generic.values() for word in rows))
        for rows in vectors.values():
            for word, answer in rows:
                self.assertEqual(bench._expected("dot4", word), answer)

    def test_match_energy_after_the_later_read(self):
        baseline, _ = bench.p30()
        fresh = baseline["fresh"]
        burst = dict(verdict="pass", occupied_start=4, intervals_pj=[99] * 4 + [7] * 8,
                     occupied_pj=7)
        matched = bench.compare_energy(baseline, burst)
        self.assertEqual((matched["first_launch"], matched["periods"]), (4, 8))
        self.assertEqual(matched["p30_pj"], round(sum(fresh["intervals_pj"][4:12]) / 8, 6))
        self.assertEqual(matched["candidate_pj"], 7)
        self.assertIsNone(bench.compare_energy(baseline, dict(burst, verdict="fail")))
        with self.assertRaisesRegex(ValueError, "energy differs"):
            bench.compare_energy(baseline, dict(burst, occupied_pj=6))

    def test_fixed_read_and_independent_reference(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "fresh"
            folder.mkdir()
            ports = interface("add16")
            vectors = {"fresh": [(0xffffffff, 131070)]}
            meta = dict(words=[0xffffffff], expected_words=[131070], route_sha256={},
                        schedule={"period_ps": 1000}, corner="tt", supply_v=1.8, temperature_c=25,
                        step_ps=5, data_slew_ps=30, phase_slew_ps=40, output_load_ff=6)
            bench._write(folder / "meta.json", meta)
            burst = dict(expected_words=[131070], observed_words=[131070], route_sha256={},
                         meta_sha256=bench.digest(folder / "meta.json"), launches=1, period_ps=1000,
                         read_ps=1200, fixed_read=True, guard_ps=30, read_guard_ps=20, verdict="pass",
                         errors={}, min_margin_ps=21, stages=[dict(min_d_margin_ps=31)])
            trial = dict(bursts=dict(fresh=burst), route_sha256={}, read_ps=1200, period_ps=1000,
                         schedule=meta["schedule"], passed=True)
            bench.check_bursts("add16", ports, trial, Path(tmp), vectors, fixed=True)
            for key, value in (("fixed_read", False), ("read_ps", 1201), ("observed_words", [0])):
                bad = deepcopy(trial)
                bad["bursts"]["fresh"][key] = value
                with self.assertRaises(ValueError):
                    bench.check_bursts("add16", ports, bad, Path(tmp), vectors, fixed=True)
            with self.assertRaisesRegex(ValueError, "arithmetic reference"):
                bench.check_bursts("add16", ports, trial, Path(tmp),
                                   {"fresh": [(0xffffffff, 65534)]}, fixed=True)


if __name__ == "__main__":
    unittest.main()
