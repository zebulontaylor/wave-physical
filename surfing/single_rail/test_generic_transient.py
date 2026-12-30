"""Exercise arbitrary port order and relay checks with a sampled two-bank burst."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.single_rail import generic_transient, spice
from surfing.wires.report import digest


WORDS = [0, 0x401, 0x401, 0x802, 0]
PORTS = [f"o{i}" for i in range(12)]
INPUTS = [f"i{i}" for i in range(12)]
BOUNDS = dict(min_leaf_ps=280, min_eval_ps=90, x_late_ps=70, reset_late_ps=60)
SCHEDULE = dict(period_ps=600, guard_ps=30, phases_ps=[0, 600], widths_ps=[300, 300],
                eval_ps=[100, 700], eval_width_ps=100, stages=[BOUNDS, BOUNDS])


def fixture():
    """List the final relays in reverse order to distinguish bit order from cell order."""
    launches = [600 * (i + 1) for i in range(len(WORDS))]
    time = list(range(0, launches[-1] + 1501, 5))
    meta = dict(words=WORDS, expected_words=WORDS.copy(), input_ports=INPUTS, output_ports=PORTS,
                relay_counts=[1, 12], launches_ps=launches, period_ps=600, guard_ps=30,
                supply_v=1, area_um2=100, step_ps=5, stop_ps=time[-1], schedule=SCHEDULE,
                stages=[], outputs={})
    volts = {"i(vdd)": [-.001] * len(time)}
    for bank, bits in enumerate(([10], reversed(range(12)))):
        offset = bank * 600
        stage = dict(BOUNDS, root=f"phase{bank}", eval_root=f"eval{bank}",
                     open_ps=offset, close_ps=offset + 300, eval_open_ps=offset + 100,
                     eval_close_ps=offset + 200, pulses=[])
        meta["stages"].append(stage)
        for root, start, end in ((stage["root"], 0, 300), (stage["eval_root"], 100, 200)):
            volts[root] = [0] * len(time)
            for launch in launches:
                left, right = (launch + offset + start) // 5, (launch + offset + end) // 5
                volts[root][left:right] = [1] * (right - left)
                volts[root][left] = volts[root][right] = .5
        for bit in bits:
            name = f"l{bank}_{bit}"
            pins = {pin: f"pin_{name}_{pin}" for pin in ("fast", "e", "d", "x")}
            values = [(word >> bit) & 1 for word in WORDS]
            pulse = dict(name=name, values=values, **pins)
            stage["pulses"].append(pulse)
            for node in pins.values():
                volts[node] = [0] * len(time)
            for launch, value in zip(launches, values, strict=True):
                for pin, start, end, level in (("fast", 25, 325, 1), ("e", 140, 240, 1),
                                               ("d", 0, 600, value), ("x", 175, 350, value)):
                    left, right = (launch + offset + start) // 5, (launch + offset + end) // 5
                    volts[pins[pin]][left:right] = [level] * (right - left)
            if bank:
                pulse["output"] = PORTS[bit]
                meta["outputs"][PORTS[bit]] = values
                volts[PORTS[bit]] = volts[pins["x"]].copy()
    return meta, time, volts


class GenericTransientTest(unittest.TestCase):
    def test_fixed_read_and_occupied_energy(self):
        result = generic_transient.audit(*fixture())
        self.assertTrue(result["passed"], result["diagnostics"])
        self.assertEqual(result["observed_words"], WORDS)
        self.assertEqual(result["occupied_start"], 2)
        self.assertEqual(result["intervals_pj"], [.6] * len(WORDS))
        self.assertEqual(result["occupied_pj"], .6)
        self.assertEqual(result["energy_pj"], result["before_first_edge_pj"]
                         + sum(result["intervals_pj"]) + result["drain_pj"])
        fixed = generic_transient.audit(*fixture(), read_ps=result["read_ps"])
        self.assertTrue(fixed["passed"])
        self.assertTrue(fixed["fixed_read"])
        self.assertIn("read", generic_transient.audit(*fixture(), read_ps=920)["errors"])

    def test_internal_faults_and_remote_unknown(self):
        for pin, stamp, level, failure in (("pin_l0_10_d", 1350, 0, "d"),
                                           ("pin_l0_10_e", 1380, 0, "e"),
                                           ("pin_l0_10_fast", 1300, 0, "fast"),
                                           ("pin_l0_10_x", 1430, .6, "x"),
                                           ("pin_l0_10_x", 1600, .2, "reset"),
                                           ("o10", 2060, .5, "output")):
            with self.subTest(pin=pin, stamp=stamp):
                meta, time, volts = fixture()
                volts[pin][stamp // 5] = level
                result = generic_transient.audit(meta, time, volts, read_ps=860)
                self.assertFalse(result["passed"])
                self.assertIn(failure, result["errors"])
                self.assertEqual(result["observed_words"][1], None if pin == "o10" else WORDS[1])

    def test_reject_bad_inventory_or_trace(self):
        for part in ("count", "alias", "output", "expected", "probe", "launch"):
            with self.subTest(part=part):
                meta, time, volts = fixture()
                if part == "count":
                    meta["stages"][0]["pulses"].clear()
                elif part == "alias":
                    meta["stages"][0]["pulses"][0]["d"] = "o10"
                elif part == "output":
                    meta["stages"][1]["pulses"][0]["output"] = "o0"
                elif part == "expected":
                    meta["expected_words"][1] = 0
                elif part == "probe":
                    del volts["pin_l0_10_fast"]
                elif part == "launch":
                    meta["launches_ps"][0] += 5
                with self.assertRaises(ValueError):
                    generic_transient.audit(meta, time, volts)

    def test_stage_packed_ports_and_check_netlist_hash(self):
        with TemporaryDirectory() as tmp:
            candidate = Path(tmp)
            interface = dict(inputs=["i0", "i1"], outputs=["o0", "o1"])
            cells = [dict(name=f"l0_{i}", type="pulse_relay", stage=0,
                          pins=dict(D=f"i{i}", E="eval0", FAST="phase0", X=f"o{1-i}"))
                     for i in range(2)]
            design = dict(interface, cells=cells, banks=[dict(relays=2)],
                          phases=["phase0"], evaluates=["eval0"])
            names = {port: port for port in ["i0", "i1", "o0", "o1", "eval0", "phase0"]}
            for cell in cells:
                for pin in cell["pins"]:
                    name = cell["name"]
                    names[f"{name}:{pin}"] = f"pin_{name}_{pin.lower()}"
            route = candidate / "route"
            route.mkdir()
            for path in (candidate / "mapped.v", route / "mapped.v"):
                path.write_text("netlist")
            (candidate / "interface.json").write_text(json.dumps(interface))
            summary = dict(routed=True, drc=0, antennas=0, cell_counts=dict(pulse_relay=2),
                           cell_area_um2=20, coupling_ff=1,
                           sha256={"mapped.v": digest(route / "mapped.v"), "pulse_relay.spice": "test"})
            (route / "summary.json").write_text(json.dumps(summary))
            routed = design, summary, names, [], dict(coupling_ff=1)
            schedule = dict(SCHEDULE, phases_ps=[0], widths_ps=[300], eval_ps=[100], stages=[BOUNDS])
            out = candidate / "burst"
            with patch.object(spice, "load_route", return_value=routed), \
                    patch.object(spice, "stage_models", return_value={}), \
                    patch.object(spice, "stage_relay"), patch.object(spice.run, "BUILD", candidate / "tile"):
                meta = generic_transient.prepare(candidate, schedule, out, [0, 1, 2], interface=interface)
                self.assertEqual(meta["expected_words"], [0, 2, 1])
                self.assertEqual(meta["sha256"]["run.sp"], digest(out / "run.sp"))
                deck = (out / "run.sp").read_text()
                for node in generic_transient.inventory(meta) - {"i(vdd)"}:
                    self.assertIn(f"v({node})", deck)
                (candidate / "mapped.v").write_text("changed")
                with self.assertRaisesRegex(ValueError, "stale routed netlist"):
                    generic_transient.prepare(candidate, schedule, candidate / "retry", [0], interface=interface)
