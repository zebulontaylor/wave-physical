"""Offline tests for frozen holdouts and device assignments."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
SURF = HERE.parent
sys.path.insert(0, str(SURF.parent))

from surfing.compile_ocv import settings, split, stresses
from surfing.compile_ocv.__main__ import passed
from surfing.compile_ocv.registered import margins
from surfing.reference import hd

POWER = SURF/"power_opt/route.json"
AUTO = SURF/"compile/evidence/automatic"
PORTS = SURF/"compile_io/evidence"
BALANCED = PORTS/"routed-small_hd-balanced/holdout/results.json"


def read(path):
    return json.loads(path.read_bytes())


class FrozenTests(unittest.TestCase):
    def test_hd_paths(self):
        kinds = dict(xinv0="clkinv_4", xl0="dlxtn_1", xout0="dfxtp_1",
                     xlc0="clkbuf_4", xcap0_0b="clkinv_4", xspine0="clkinv_4")
        shifts = split({k: hd.PREFIX+v for k, v in kinds.items()}, 25)
        self.assertEqual(shifts, dict(xinv0=25, xl0=25, xout0=25, xlc0=-25, xcap0_0b=-25,
                                      xspine0=-25))
        with self.assertRaises(ValueError):
            split({"xout0":hd.PREFIX+"dfxtp_1", "xy":hd.PREFIX+"clkinv_4"}, 25)

    def test_registered_time_binding(self):
        row = read(BALANCED)
        self.assertEqual(list(settings(row)), [325])
        for key in ("read_delay_ps", "cycles", "high_ps", "useful"):
            with self.assertRaises(ValueError):
                settings(dict(row, **{key:row[key]+1}))
        for guard in (0, 1, 2):
            bad = deepcopy(row)
            bad["port_samples"][guard][-1]["time_ps"] += 1
            with self.assertRaises(ValueError):
                settings(bad)
        reject = settings(read(PORTS/"routed-small_hd/holdout/results.json"))[337]
        self.assertFalse(passed(reject))
        self.assertEqual(margins(reject)["q_guard_bad_bits"], [0, 0, 0])
        self.assertLess(margins(reject)["launch_slack_ps"]["tx_pre"], 0)

    def test_stress_assignment(self):
        kinds = {"xb1":"surf_tap_240", "xp4":"inv_055", "xtx0":"surf_tx2",
                 "xg3":"sxor", "xrx0":"surf_rx"}
        self.assertEqual(split(kinds, 25), {"xb1":-25, "xp4":-25, "xtx0":25, "xg3":25, "xrx0":25})
        with self.assertRaises(ValueError):
            split(dict(kinds, unknown="new_kind"), 25)
        self.assertEqual(list(stresses([1, 2], 25)),
                         [("mm1", 1, 0), ("mm2", 2, 0), ("d25", 0, 25), ("t25", 0, -25)])
        self.assertEqual(list(stresses([0], 0)), [("mm0", 0, 0)])
        for seeds, mv in (([1, 1], 25), ([-1], 25), ([1], -25)):
            with self.assertRaises(ValueError):
                list(stresses(seeds, mv))

    def test_training_selection(self):
        archive = read(POWER)
        self.assertEqual(list(settings(archive)), [360, 265])
        self.assertFalse(passed(archive["train"]["250"]))
        self.assertEqual(archive["train"]["250"]["q_errors"], 0)
        for key in ("selected_ps", "read_ps", "words", "high_ps", "spef_sha256"):
            bad = deepcopy(archive)
            if key == "selected_ps":
                bad[key] = 250
            elif key == "words":
                for row in bad["train"].values():
                    row["source"]["words"][0] = bad["holdout"]["360"]["source"]["words"][0]
            elif key == "high_ps":
                bad["train"]["265"]["source"]["high_ps"] = 260
            else:
                bad["holdout"]["265"][key] = 0
            with self.assertRaises(ValueError):
                settings(bad)

    def test_keep_electrical_rejection(self):
        rejected = read(AUTO/"add8_wave_ss/holdout.json")
        row = settings(rejected)[1080]
        self.assertFalse(passed(row))
        self.assertEqual(set(row["errors"]), {"driver", "logic_input"})
        self.assertFalse(any(s["bad_bits"] for s in row["q"]["samples"]))
        self.assertTrue(passed(settings(read(AUTO/"add8_wave_ss_expanded/holdout.json"))[1200]))
        for key in ("fixed", "guard_ps", "read_ps"):
            bad = deepcopy(rejected)
            bad["q"][key] = 0
            with self.assertRaises(ValueError):
                settings(bad)


class EvidenceTests(unittest.TestCase):
    def check_archive(self, name, reference, cases):
        result = read(HERE/name)
        frozen = read(reference)
        self.assertEqual(result["frozen_sha256"], sha256(reference.read_bytes()).hexdigest())
        cfg = {str(h): r for h, r in settings(frozen).items()}
        self.assertEqual(set(result["nominal"]), set(cfg))
        self.assertEqual(result["guard_ps"], 20)
        for h, row in cfg.items():
            for k, v in result["nominal"][h].items():
                self.assertEqual(row[k], v)
            for k in ("graph_sha256", "read_ps", "corner", "step_ps", "data_offset_ps",
                      "supply_v", "temperature_c"):
                self.assertEqual(result[k], row[k])
            self.assertEqual(result["spef_sha256"], row.get("annotation", row)["spef_sha256"])
            self.assertEqual(result["period_ps"], row["source"]["period_ps"])
            self.assertEqual(result["words"], row["source"]["words"])
        inv = result["inventory"]
        self.assertEqual(inv["model_pins_sha256"], sha256((SURF/"models.sha256").read_bytes()).hexdigest())
        self.assertEqual(result["coupling_caps"], 2146)
        self.assertEqual(inv["devices"], 2345)
        self.assertEqual(sum(inv["bins"].values()), inv["devices"])
        self.assertEqual(inv["parameter_count"], sum((4 if b.startswith("p.") else 3)*n
                                                     for b, n in inv["bins"].items()))
        self.assertEqual(inv["coverage"]["q_bits"], 54)
        self.assertEqual(set(result["trials"]), {case[0] for case in cases})
        readbacks, payloads = set(), set()
        for label, seed, shift in cases:
            trial = result["trials"][label]
            self.assertEqual((trial["seed"], trial["data_mv"], trial["timing_mv"]),
                             (seed, shift, -shift))
            readbacks.add(trial["model"]["readback_sha256"])
            self.assertEqual(set(trial["widths_ps"]), set(cfg))
            for h, row in trial["widths_ps"].items():
                payloads.add(row["samples_sha256"])
                self.assertNotEqual(row["samples_sha256"], cfg[h]["samples_sha256"])
                self.assertEqual(row["q_bad_bits"], 0)
                self.assertIsNone(row["q_failure"])
                self.assertGreaterEqual(min(row["q_margin_ps"]), result["guard_ps"])
                self.assertEqual(row["active_start"], 3)
                self.assertGreater(row["active_pj"], 0)
                self.assertEqual(row["verdict"], "fail" if row["errors"] else "pass")
                if passed(row):
                    self.assertGreater(min(row["overlap_gap_ps"].values()), 0)
                    self.assertGreater(min(row["joint_low_ps"].values()), 0)
                    for actual, expected, bad, peak, reset in row["quality"].values():
                        self.assertEqual((actual, bad), (expected, 0))
                        self.assertGreaterEqual(peak, 1.62)
                        self.assertLess(reset, .18)
        self.assertEqual(len(readbacks), len(cases))
        self.assertEqual(len(payloads), len(cases)*len(cfg))
        for h, row in cfg.items():
            expected = passed(row) and all(passed(t["widths_ps"][h]) for t in result["trials"].values())
            self.assertEqual(result["passed"][h], expected)
        return result

    def test_power(self):
        result = self.check_archive("power.json", POWER, list(stresses([1, 2], 25)))
        self.assertEqual(result["passed"], {"360":False, "265":True})
        for label, trial in result["trials"].items():
            before, after = (trial["widths_ps"][k] for k in ("360", "265"))
            self.assertLess(after["timing_peak"]["volts"], before["timing_peak"]["volts"])
            self.assertGreater(after["joint_low_ps"]["logic_input"], before["joint_low_ps"]["logic_input"])
            if label == "t25":
                self.assertEqual(before["errors"], {"driver":1, "logic_input":1})
                self.assertEqual(before["first"]["driver"]["pin"], "t67")
                self.assertEqual(before["logic_reset"]["pin"], "pin_xg90_at")
                self.assertGreater(before["logic_reset"]["volts"], .18)
                self.assertEqual(before["joint_low_ps"]["logic_input"], 0)
                self.assertEqual(after["joint_low_ps"]["logic_input"], 80)
            else:
                self.assertTrue(passed(before))
                for k in ("energy_pj", "active_pj"):
                    self.assertLess(after[k], before[k])

    def test_automatic(self):
        result = self.check_archive("automatic.json", AUTO/"add8_wave_tt/holdout.json",
                                    list(stresses([1], 0)))
        self.assertEqual(result["passed"], {"340":True})
        power = read(HERE/"power.json")
        self.assertEqual(result["trials"]["mm1"]["model"], power["trials"]["mm1"]["model"])
        self.assertNotEqual(result["words"], power["words"])

    def test_registered(self):
        from surfing.compile_io import check
        from surfing.registered_pvt import limits
        from surfing.readout.registered import capture_failure

        data, base = read(HERE/"registered.json"), read(BALANCED)
        self.assertEqual(data["frozen_sha256"], sha256(BALANCED.read_bytes()).hexdigest())
        self.assertEqual(data["graph_sha256"], base["graph_sha256"])
        self.assertEqual(data["spef_sha256"], base["annotation"]["spef_sha256"])
        self.assertEqual(data["nominal"]["325"]["deck_sha256"], base["deck_sha256"])
        self.assertTrue(passed(data["nominal"]["325"]))
        reg, inv = data["registered"], data["inventory"]
        self.assertEqual(reg["port_bits"], 64)
        self.assertEqual(reg["useful"], 8)
        self.assertEqual(reg["launch_reserve_ps"], 10)
        self.assertEqual(reg["hd_pins_sha256"], sha256((hd.HERE/"models.sha256").read_bytes()).hexdigest())
        self.assertEqual(inv["devices"], 3392)
        self.assertEqual(sum(n for k, n in inv["bins"].items() if k.startswith("h.")), 1134)
        self.assertEqual(inv["parameter_count"], sum(
            n*(3 if k.startswith("n.") else 4) for k, n in inv["bins"].items()))
        self.assertEqual(data["words"], base["source"]["words"])
        self.assertEqual(data["read_ps"], base["read_ps"])
        self.assertEqual(data["data_offset_ps"], base["data_offset_ps"])
        self.assertEqual(data["passed"], {"325":False})
        bits = range(inv["coverage"]["receivers"])
        d = dict(base, capture_q=[f"out{i}" for i in bits],
                 capture_clocks=[f"pin_xout{i}_clk" for i in bits],
                 pins=dict(q=[f"pin_xout{i}_d" for i in bits],
                           outputs=[[f"pin_xrx{i}_one", f"pin_xrx{i}_zero"] for i in bits]))
        self.assertEqual(set(data["trials"]), {"mm1", "d25", "t25"})
        for label, trial in data["trials"].items():
            row = trial["widths_ps"]["325"]
            self.assertEqual(row["q_guard_bad_bits"], [0, 0, 0])
            self.assertGreaterEqual(min(row["q_margin_ps"]), data["guard_ps"])
            self.assertTrue(row["drivers_passed"])
            self.assertGreater(row["quiet_ps"], 0)
            launch = limits.launch(data["corner"], row["input"], data["period_ps"])
            self.assertEqual(launch["slack_ps"], row["launch_slack_ps"])
            slack = min(launch["slack_ps"][k] for k in ("tx_pre", "tx_post", "ext_pre", "ext_post"))
            self.assertEqual(row["launch_reserve_met"], slack >= reg["launch_reserve_ps"])
            payload = (HERE/"pins"/f"{label}.json").read_bytes()
            self.assertEqual(sha256(payload).hexdigest(), row["events_sha256"])
            output = check.capture(d, json.loads(payload))
            self.assertEqual(output["budget_ps"], row["capture_budget_ps"])
            self.assertEqual(output["margin_ps"], row["capture_margin_ps"])
            self.assertEqual(capture_failure(output), row["errors"].get("capture"))
        self.assertTrue(passed(data["trials"]["mm1"]["widths_ps"]["325"]))
        rejected = data["trials"]["d25"]["widths_ps"]["325"]
        self.assertFalse(passed(rejected))
        self.assertEqual(rejected["verdict"], "pass")
        self.assertEqual(rejected["tx_witness"]["tx_pre"], [21, 1])
        reverse = data["trials"]["t25"]["widths_ps"]["325"]
        self.assertFalse(passed(reverse))
        self.assertEqual(reverse["verdict"], "pass")
        self.assertEqual(reverse["tx_witness"]["tx_post"], [6, 0])
        # Opposite timing shifts constrain opposite sides of the same data phase.
        self.assertLess(rejected["launch_slack_ps"]["tx_pre"] +
                        reverse["launch_slack_ps"]["tx_post"], 2*reg["launch_reserve_ps"])


if __name__ == "__main__":
    unittest.main()
