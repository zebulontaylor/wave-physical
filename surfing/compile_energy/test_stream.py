"""Test VDD partitions against the registered tile controls."""

import gzip
from pathlib import Path
from struct import iter_unpack
import unittest

from surfing.matched_power import energy
from surfing.compile_energy import stream


class Stream(unittest.TestCase):
    def test_occupied_and_drain(self):
        reports = stream.read(energy.HERE / "results.json")
        for name, cycles in (("pipe2d", 2), ("tile624", 3)):
            with self.subTest(name=name):
                reference = reports["energy"][name]
                data = gzip.decompress((energy.HERE / f"{name}.iv.gz").read_bytes())
                t, current = zip(*iter_unpack("<dd", data))
                row = dict(reports[name], cycles=cycles, useful=6, energy_pj=reference["total_pj"])
                result = stream.integrate(row, t, current)
                self.assertEqual(result["drain_clocks"], cycles)
                self.assertEqual(result["occupied_root_indices"], [3, 4, 5])
                self.assertEqual(result["occupied_changed_root_indices"], [3, 4])
                self.assertEqual(result["burst_pj_per_launch"], reference["burst_pj_per_tile"])
                for key in ("before_first_edge_pj", "root_intervals_pj", "tail_pj",
                            "occupied_pj_per_cycle", "occupied_changed_pj_per_cycle",
                            "occupied_mw"):
                    self.assertEqual(result[key], reference[key])

    def test_short_burst_has_no_occupied_mean(self):
        src = dict(period_ps=2, rise_ps=1, words=[0, 1, 1], stop_ps=8)
        row = dict(source=src, cycles=1, useful=2, energy_pj=8,
                   samples=9, step_ps=1, supply_v=1)
        result = stream.integrate(row, list(range(9)), [-1]*9)
        self.assertIsNone(result["occupied_pj_per_cycle"])
        self.assertEqual(result["burst_pj_per_launch"], 4)
        with self.assertRaisesRegex(ValueError, "different|differs"):
            stream.integrate(row, list(range(9)), [-2]*9)
        with self.assertRaisesRegex(ValueError, "bad supply"):
            stream.integrate(row, list(range(9)), [-1]*8+[float("nan")])


HERE = Path(__file__).resolve().parent
DATA = HERE / "evidence/registered"
GRAPH = HERE.parent / "compile_route/evidence/partition/dot4_wave.json"
VECTORS = dict(train=HERE.parent / "compile_dot/dot4_wave.hex",
               test=HERE.parent / "compile_dot/dot4_wave_holdout.hex",
               stress=DATA / "stress.hex")


class Dot(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.g = stream.read(GRAPH)

    def test_vectors(self):
        def dot(w):
            return sum((w >> k & 15) * (w >> (k + 16) & 15) for k in range(0, 16, 4))

        words = {}
        for case in ("train", "test", "stress"):
            pairs = stream.emit.vectors(VECTORS[case])
            words[case] = [w for w, _ in pairs]
            self.assertEqual([y for _, y in pairs], [dot(w) for w, _ in pairs])
            self.assertEqual([y for _, y in pairs], [stream.emit.evaluate(self.g, w)[1] for w, _ in pairs])
        self.assertFalse(set(words["train"]) & set(words["test"] + words["stress"]))
        self.assertEqual(words["train"], stream.registered.operands("dot4"))
        # Take row 1 and column 1 from the original two-by-two matrix burst.
        stress = stream.registered.operands("tile", True)
        self.assertEqual(words["stress"], [(w>>16 & 65535) | (w>>48 << 16) for w in stress])

    def test_rejected_trial(self):
        f = DATA / "estimated/trial-0"
        row = stream.read(f / "results.json")
        self.assertEqual(set(row["errors"]), {"capture", "read"})
        self.assertFalse(row["core"]["errors"])
        self.assertEqual(row["source"]["period_ps"], 720)
        with self.assertRaisesRegex(ValueError, "out4 expected"):
            stream.validate(f, row, self.g)
        self.assertFalse((f / "power.json").exists())

    def test_training(self):
        folder = DATA / "estimated"
        trial = folder / "trial-1"
        frozen = stream.read(folder / "frozen.json")
        row = stream.read(trial / "results.json")
        self.assertEqual(frozen["training"], stream.schedule.brief(row, trial, row))
        self.assertEqual(frozen["annotation"], row["annotation"])
        self.assertEqual(frozen["schedule"], stream.schedule.setting(900, 2))
        self.assertEqual(stream.samples(row, self.g), stream.emit.vectors(VECTORS["train"]))
        result = stream.verify(self.g, trial)
        self.assertEqual(result["occupied_changed_root_indices"], [3, 4])
        self.assertLess(result["occupied_pj_per_cycle"], result["burst_pj_per_launch"])
        self.assertEqual(result["drain_clocks"], 3)
        self.assertEqual(row["annotation"]["mode"], "estimated")
        self.assertEqual(row["profile"], "weak")
        self.assertEqual(row["cells"]["surf_tx2"], 32)
        self.assertEqual(row["cells"]["sky130_fd_sc_hd__dlxtn_1"], 32)
        self.assertEqual(row["cells"]["sky130_fd_sc_hd__dfxtp_1"], 10)

    def test_reject_changed_pin_or_pulse(self):
        folder = DATA / "estimated/trial-1"
        row = stream.read(folder / "results.json")
        with self.assertRaisesRegex(ValueError, "different local pin"):
            stream.validate(folder, dict(row, events_sha256="0"*64), self.g)
        row["port_samples"][1][0]["high"] = "0x1"
        with self.assertRaisesRegex(ValueError, "incorrect guarded"):
            stream.validate(folder, row, self.g)
        row = stream.read(folder / "results.json")
        for block in (row, row["core"]):
            block["quality"]["gates"]["max_reset"]["volts"] = 0.18
        with self.assertRaisesRegex(ValueError, "pulse or reset"):
            stream.validate(folder, row, self.g)

    def test_frozen_holdout(self):
        folder = DATA / "estimated"
        plan = stream.read(folder / "schedule.json")
        frozen = folder / "frozen.json"
        self.assertEqual(plan["frozen_sha256"], stream.sha256(frozen.read_bytes()).hexdigest())
        self.assertEqual(plan["selected"], stream.read(frozen)["schedule"])
        rejected, selected = plan["trials"]
        self.assertEqual(stream.read(frozen)["training"], selected)
        first = stream.read(folder / rejected["path"] / "results.json")
        ranges = stream.schedule.windows(first, rejected["transition_bounds"])
        self.assertEqual(rejected["period_ranges"], ranges)
        attempts = stream.schedule.proposals(first, first, ranges)
        self.assertEqual(attempts[0], plan["selected"])
        self.assertTrue(plan["passed"])
        holdout = folder / "holdout"
        row = stream.read(holdout / "results.json")
        trial = stream.read(folder / selected["path"] / "results.json")
        self.assertEqual(plan["holdout"], stream.schedule.brief(row, holdout, row))
        self.assertEqual(stream.samples(row, self.g), stream.emit.vectors(VECTORS["test"]))
        for field in ("cells", "cycles", "read_ps", "high_ps", "data_offset_ps",
                      "annotation", "profile", "includes_sha256", "read_delay_ps"):
            self.assertEqual(row[field], trial[field])
        power = stream.verify(self.g, holdout)
        self.assertEqual(power["occupied_changed_root_indices"], [3, 4, 5])
