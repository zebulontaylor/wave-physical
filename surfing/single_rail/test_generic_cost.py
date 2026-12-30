"""Exercise path, pulse and energy scoring without a seed mapping."""

from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import networkx as nx

from surfing.single_rail import generic_cost as cost, generic_schedule, map as mapper


def mapping(stages=2):
    # One delayed XOR input creates a pulse on a simultaneous 00 -> 11.
    gates = {3: ("clkdlybuf4s25_1", {"A": 1}),
             4: ("xor2_1", {"A": 3, "B": 2}),
             5: ("inv_1", {"A": 4}),
             6: ("and2_1", {"A": 1, "B": 4})}
    graph = nx.DiGraph((src, dst) for dst, (_, pins) in gates.items() for src in pins.values())
    assignment = {n: stages - 1 if n in (5, 6) else 0 for n in graph}
    return mapper.assemble(graph, gates, [1, 2], [5, 6], stages, None, pulse=True,
                           assignment=assignment,
                           interface=dict(inputs=["a", "b"], outputs=["inverted", "masked"]))


class FixedLibrary:
    def __init__(self):
        self.area = {mapper.RELAY: 10}
        self.caps = {(mapper.RELAY, p): c for p, c in cost.RELAY_CAP.items()}
        self.power, self.edges = {}, {}
        energy = ((1, 1000), (1, 1000), ((2, 2), (2, 2)))
        for cell in mapping()["cells"]:
            kind = cell["type"]
            if kind == mapper.RELAY:
                continue
            self.area[kind] = 5
            pins = [p for p in cell["pins"] if p != mapper.output_pin(kind)]
            self.caps.update({(kind, p): 2 for p in pins})
            self.edges[kind] = []
            for dst in (0, 1):
                self.power[kind, dst] = [(p, energy) for p in pins]
                src = 1 - dst if kind == "inv_1" else dst
                for pin in pins:
                    self.edges[kind].append((pin, src, dst))
                    if kind == "xor2_1":
                        self.edges[kind].append((pin, 1 - src, dst))

    def delay(self, kind, pin, src, out, slew, load):
        return (480 if kind in mapper.DELAYS else 30) + load, 10 + load


class GenericCostTest(unittest.TestCase):
    def setUp(self):
        lib = patch.object(cost, "library", return_value=FixedLibrary())
        lib.start()
        self.addCleanup(lib.stop)

    def test_data_activity_and_glitch_energy(self):
        design = mapping(1)
        saved = deepcopy(design)
        idle = cost.estimate(design, words=[0, 0])
        toggled = cost.estimate(design, words=[0, 3])
        self.assertEqual(design, saved)
        self.assertEqual(idle["energy_fj"]["data"], 0)
        self.assertGreater(toggled["energy_fj"]["data"], 0)
        self.assertEqual(idle["energy_fj"]["tree"], toggled["energy_fj"]["tree"])
        self.assertGreater(idle["energy_fj"]["tree"], 0)
        self.assertGreater(toggled["activity"][0]["glitches"], 0)
        self.assertEqual(idle["static_period_ps"], toggled["static_period_ps"])
        self.assertGreater(toggled["period_ps"], idle["period_ps"])
        self.assertAlmostEqual(toggled["energy_pj"], sum(toggled["energy_fj"].values()) / 1000, 6)
        self.assertEqual(toggled, cost.estimate(saved, words=[0, 3]))
        json.dumps(toggled, allow_nan=False)

    def test_pin_inventory_and_explicit_wire_reuse(self):
        design = mapping()
        ideal = {net: dict(cap_ff=0, max_res_ohm=0) for net in cost.loads(design)}
        data = cost.measure(design, rc=ideal)
        self.assertEqual(data.loads["a"], 2 + cost.RELAY_CAP["D"])
        self.assertEqual(data.loads["inverted"], cost.OUTPUT_FF)
        self.assertEqual(data.loads["eleaf0_0"], 2 * cost.RELAY_CAP["E"])
        self.assertEqual(data.arrivals["a"]["first_ps"], -12)
        record = dict(cap_ff=8, max_res_ohm=3000)
        routed = cost.measure(design, rc=dict(ideal, n3=record))
        self.assertEqual(routed.loads["n3"] - data.loads["n3"], 8)
        self.assertGreater(routed.arrivals["n3"]["settled_ps"], data.arrivals["n3"]["settled_ps"] + 8)
        self.assertEqual(cost.estimate(design, rc=ideal)["wires"], "routed")
        with self.assertRaisesRegex(ValueError, "wire inventory"):
            cost.estimate(design, rc={"n3": record})
        self.assertEqual(cost.estimate(design, rc={"n3": record}, partial_rc=True)["wires"], "partial")
        with self.assertRaisesRegex(ValueError, "invalid RC"):
            cost.loads(design, rc=dict(ideal, n3={"cap_ff": float("nan")}))

    def test_three_banks_and_reset(self):
        design = mapping(3)
        model = cost.measure(design)
        self.assertEqual(model.bounds, cost.timing(design))
        self.assertEqual(model.arrivals, cost.arrivals(design))
        # The middle bank forwards both relay outputs, with no new gates.
        for index in (0, 1):
            previous = model.bounds[index]["relays"][0]
            nxt = model.bounds[index + 1]["relays"][0]
            self.assertGreater(nxt["settled_ps"], previous["eval_late_ps"])
            self.assertGreater(nxt["reset_settled_ps"], previous["fall_late_ps"])
        score = cost.estimate(design)
        self.assertTrue(score["feasible"])
        self.assertEqual(len(score["activity"]), 3)
        self.assertEqual(score["area_um2"], 5 * (len(design["cells"]) + 6))

    def test_repaired_tree_and_bad_bounds(self):
        design = mapping()
        bounds = cost.timing(design)
        expected = cost.estimate(design, bounds=bounds)
        self.assertTrue(expected["opensta"])
        self.assertGreaterEqual(expected["min_eval_high_90_ps"], 30)
        damaged = deepcopy(bounds)
        damaged[0]["relays"][0]["eval_fall_early_ps"] -= 60
        failed = cost.estimate(design, bounds=damaged)
        self.assertFalse(failed["feasible"])
        self.assertIn("high time", failed["rejection"])
        self.assertGreater(failed["period_ps"], expected["period_ps"])
        longer = deepcopy(bounds)
        longer[0]["relays"][0]["eval_rise_slew_ps"] = 400
        slower = cost.estimate(design, bounds=longer)
        self.assertGreater(slower["eval_width_ps"], expected["eval_width_ps"])
        self.assertGreater(slower["period_ps"], expected["period_ps"])
        with self.assertRaisesRegex(ValueError, "bank count"):
            cost.estimate(design, bounds=bounds[:1])
        with self.assertRaisesRegex(ValueError, "missing STA"):
            cost.estimate(design, bounds=bounds[::-1])
        bounds[0]["relays"].append(bounds[0]["relays"][0])
        with self.assertRaisesRegex(ValueError, "duplicate STA"):
            cost.estimate(design, bounds=bounds)


class GenericLibraryTest(unittest.TestCase):
    def test_opensta_bounds(self):
        liberty = Path(os.environ.get("SKY130HD", cost.route.OPENROAD / "test/sky130hd")) / mapper.TT
        if not liberty.is_file() or not shutil.which("sta"):
            self.skipTest("requires OpenSTA and the SKY130 HD TT library")
        design = mapping()
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            mapper.emit(folder, design)
            (folder / "design.json").write_text(json.dumps(design))
            bounds = generic_schedule.estimate(folder, liberty=liberty)
        estimated = cost.estimate(design, liberty=liberty, bounds=bounds)
        self.assertEqual(estimated["static_period_ps"], generic_schedule.choose(bounds)["period_ps"])
        self.assertTrue(estimated["feasible"])
        self.assertGreater(estimated["energy_pj"], 0)
        self.assertEqual(estimated["area_um2"], 143.888)
        lib = cost.library(liberty)
        for src in (0, 1):
            for out in (0, 1):
                self.assertGreater(lib.delay("xor2_1", "A", src, out, 20, 5)[0], 0)


if __name__ == "__main__":
    unittest.main()
