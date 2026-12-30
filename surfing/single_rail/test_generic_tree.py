"""Exercise pulse distribution independently of routing and transient simulation."""

from collections import Counter
from copy import deepcopy
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from surfing.single_rail import generic_cost, generic_proof, generic_schedule, generic_tree
from surfing.single_rail import map as mapper


def fixture(count, stages=1):
    inputs = [f"i{i}" for i in range(count)]
    outputs = [f"o{i}" for i in range(count)]
    phases = [f"phase{i}" for i in range(stages)]
    evaluates = [f"eval{i}" for i in range(stages)]
    cells = []
    for stage in range(stages):
        fast, enable = f"f{stage}", f"e{stage}"
        for root, net in ((phases[stage], fast), (evaluates[stage], enable)):
            cells.append(dict(name="clk_" + net, type=mapper.BUFFER, stage=stage,
                              pins=dict(A=root, X=net)))
        for i in range(count):
            source = inputs[i] if not stage else f"q{stage - 1}_{i}"
            data = f"d{stage}_{i}"
            cells.append(dict(name=f"g{stage}_{i}", type=mapper.BUFFER, stage=stage,
                              pins=dict(A=source, X=data)))
            result = outputs[i] if stage == stages - 1 else f"q{stage}_{i}"
            cells.append(dict(name=f"relay_{stage}_{i}", type=mapper.RELAY, stage=stage,
                              pins=dict(D=data, E=enable, FAST=fast, X=result)))
    return dict(inputs=inputs, outputs=outputs, phases=phases, evaluates=evaluates, cells=cells,
                banks=[dict(relays=count, depth=1) for _ in phases], sha256={"mapped.v": "parent"})


def depths(design, pin):
    depth = dict.fromkeys(design["phases"] + design["evaluates"], 0)
    result = {}
    for cell in design["cells"]:
        pins = cell["pins"]
        if cell["type"] == mapper.BUFFER and pins["A"] in depth:
            depth[pins["X"]] = depth[pins["A"]] + 1
        if cell["type"] == mapper.RELAY:
            result[cell["name"]] = depth[pins[pin]]
    return result


class Buffer:
    caps = {(mapper.BUFFER, "A"): 2}

    def delay(self, kind, pin, src, dst, slew, load):
        return 100 + load, 5 * load


class NarrowBuffer(Buffer):
    def delay(self, kind, pin, src, dst, slew, load):
        return 100 + (1 + 2 * src) * load, 2 * load


class TreeTest(unittest.TestCase):
    def setUp(self):
        for mock in (patch.object(generic_cost, "library", return_value=Buffer()),
                     patch.object(generic_cost, "loads", side_effect=self.loads)):
            mock.start()
            self.addCleanup(mock.stop)

    @staticmethod
    def loads(design, **kwargs):
        return {net: 0 for c in design["cells"] for net in c["pins"].values()}

    def proposals(self, design, *, late=(), wire=1, limit=8):
        bounds = []
        for i, bank in enumerate(design["banks"]):
            rows = []
            for c in design["cells"]:
                if c["type"] != mapper.RELAY or c["stage"] != i:
                    continue
                name = c["name"]
                start = 320 if name in late else 40
                rows.append(dict(name=name, first_ps=start, settled_ps=start + 90,
                                 reset_first_ps=start, reset_settled_ps=start + 90,
                                 eval_load_ff=bank["relays"] * (1.4 + wire),
                                 fast_load_ff=bank["relays"] * (3.4 + wire), x_load_ff=8))
            bounds.append(dict(relays=rows))
        return dict(generic_tree.variants(design, liberty=None, bounds=bounds, limit=limit))

    def test_skew_follows_the_data_and_reset_windows(self):
        design = fixture(5, stages=2)
        late = {"relay_0_4", "relay_1_2"}
        variants = self.proposals(design, late=late)
        for label in ("skew", "paired"):
            proposal = variants[label]
            self.assertEqual({n for n, d in depths(proposal, "E").items() if d == 2}, late)
            self.assertEqual({n for n, d in depths(proposal, "FAST").items() if d == 2},
                             late if label == "paired" else set())
        changed = self.proposals(design, late={"relay_0_3"}, limit=1)
        self.assertEqual(list(changed), ["skew"])
        self.assertEqual(depths(changed["skew"], "E")["relay_0_3"], 2)
        self.assertEqual(depths(changed["skew"], "E")["relay_0_4"], 1)

    def test_wire_load_and_pulse_width_limit_fanout(self):
        design = fixture(43)
        light = self.proposals(design, wire=1)["compact"]
        heavy = self.proposals(design, wire=4)["compact"]
        for pin in ("E", "FAST"):
            counts = []
            for proposal, wire in ((light, 1), (heavy, 4)):
                fanout = Counter(c["pins"][pin] for c in proposal["cells"]
                                 if c["type"] == mapper.RELAY)
                counts.append(len(fanout))
                self.assertLessEqual(max(fanout.values()) * (generic_cost.RELAY_CAP[pin] + wire), 20)
                self.assertLessEqual(max(fanout.values()) - min(fanout.values()), 1)
            self.assertGreater(counts[1], counts[0])
        self.assertGreater(max(depths(heavy, "FAST").values()), 1)

    def test_pulse_shrink_can_limit_fanout_before_slew(self):
        with patch.object(generic_cost, "library", return_value=NarrowBuffer()):
            child = self.proposals(fixture(23))["compact"]
        for pin in ("E", "FAST"):
            fanout = Counter(c["pins"][pin] for c in child["cells"] if c["type"] == mapper.RELAY)
            self.assertLessEqual(max(fanout.values()) * (generic_cost.RELAY_CAP[pin] + 1), 10)

    def test_preserve_data_and_eliminate_duplicate_trees(self):
        design = fixture(19, stages=2)
        original = deepcopy(design)
        late = {"relay_0_7", "relay_1_3"}
        proposals = self.proposals(design, late=late)
        self.assertEqual(proposals, self.proposals(design, late=late))
        self.assertEqual(design, original)
        self.assertFalse(self.proposals(design, limit=0))
        self.assertLessEqual(len(proposals), 8)
        old = [c for c in design["cells"] if c["name"].startswith("g")]
        signatures = set()
        for proposal in proposals.values():
            generic_proof.check(proposal)
            self.assertNotIn("mapped.v", proposal["sha256"])
            self.assertEqual(old, [c for c in proposal["cells"] if c["name"].startswith("g")])
            self.assertEqual([c["stage"] for c in proposal["cells"]],
                             sorted(c["stage"] for c in proposal["cells"]))
            _, _, trees = generic_tree._parent(proposal)
            signatures.add(tuple(generic_tree._key(tree) for tree in trees.values()))
        self.assertEqual(len(signatures), len(proposals))
        self.assertEqual(len(self.proposals(fixture(1))), 1)

    def test_reject_stale_bounds_and_controls(self):
        design = fixture(4)
        with self.assertRaisesRegex(ValueError, "one timing row"):
            list(generic_tree.variants(design, liberty=None, bounds=[dict(relays=[])]))
        design["cells"][-1]["pins"]["FAST"] = "e0"
        with self.assertRaises(ValueError):
            self.proposals(design)


class LibraryTest(unittest.TestCase):
    def setUp(self):
        self.liberty = Path(os.getenv("SKY130HD", generic_cost.route.OPENROAD / "test/sky130hd")) / mapper.TT
        if not self.liberty.is_file():
            self.skipTest("requires the TT library")

    def test_routed_capacitance_changes_only_the_loaded_control(self):
        design = fixture(17)
        bounds = generic_cost.timing(design, liberty=self.liberty)
        rc = {net: dict(cap_ff=0) for net in generic_cost.loads(design, liberty=self.liberty)}
        # Exercise bounds from an STA pass supplying arrivals without pin loads.
        for row in bounds[0]["relays"]:
            for field in ("eval_load_ff", "fast_load_ff", "x_load_ff"):
                del row[field]
        light = dict(generic_tree.variants(design, liberty=self.liberty, bounds=bounds, rc=rc))
        rc["e0"]["cap_ff"] = 90
        heavy = dict(generic_tree.variants(design, liberty=self.liberty, bounds=bounds, rc=rc))
        for pin in ("E", "FAST"):
            first = {c["pins"][pin] for c in light["compact"]["cells"] if c["type"] == mapper.RELAY}
            second = {c["pins"][pin] for c in heavy["compact"]["cells"] if c["type"] == mapper.RELAY}
            if pin == "E":
                self.assertGreater(len(second), len(first))
            else:
                self.assertEqual(len(first), len(second))

    def test_real_buffer_budget_and_arrival_skew(self):
        design = fixture(23)
        # Give one path a longer logic cone than the others.
        gate = design["cells"][-2]
        design["cells"].insert(-2, dict(name="gextra", type=mapper.BUFFER, stage=0,
                                        pins=dict(A="i22", X="path")))
        design["cells"].insert(-2, dict(name="gextra2", type=mapper.BUFFER, stage=0,
                                        pins=dict(A="path", X="later")))
        gate["pins"]["A"] = "later"
        options = dict(generic_tree.variants(design, liberty=self.liberty))
        child = options["skew"]
        generic_proof.check(child)
        before, = generic_cost.timing(design, liberty=self.liberty)
        after, = generic_cost.timing(child, liberty=self.liberty)
        self.assertGreater(depths(child, "E")["relay_0_22"], depths(child, "E")["relay_0_0"])

        def spread(bank):
            rows = bank["relays"]
            return (max(r["settled_ps"] - r["eval_opening_ps"] for r in rows)
                    + max(r["eval_closing_ps"] - r["first_ps"] for r in rows))

        self.assertLess(spread(after), spread(before))
        self.assertLessEqual(after["eval_rise_slew_ps"] + after["eval_fall_slew_ps"], 200)
        plan = generic_schedule.choose([after])
        self.assertGreaterEqual(plan["min_eval_high_90_ps"], plan["guard_ps"])
        self.assertGreaterEqual(plan["min_fast_high_90_ps"], plan["guard_ps"])


if __name__ == "__main__":
    unittest.main()
