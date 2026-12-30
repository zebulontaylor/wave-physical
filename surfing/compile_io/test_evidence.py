"""Recheck the saved training decisions and independent registered reads without ngspice."""

from hashlib import sha256
import json
import os
from pathlib import Path
import unittest

from surfing.registered_pvt import limits
from surfing.readout import registered
from surfing.compile_io import bench, bursts, check, clocking, interface, schedule

HERE = Path(__file__).resolve().parent


def read(path):
    return json.loads(path.read_bytes())


class Evidence(unittest.TestCase):
    def test_areas(self):
        cores = read(HERE.parent / "compile/evidence/areas.json")
        for core, row in zip(cores, read(HERE / "areas.json"), strict=True):
            self.assertEqual(core["graph_sha256"], row["graph_sha256"])
            self.assertEqual(core["cell_area_um2"], row["core_cell_area_um2"])
            self.assertEqual(core["levels"][0], row["inputs"])
            self.assertEqual(core["spines"], row["groups"]["spine"])
            sites = sum(interface.SITES[k] * v for k, v in row["hd_cells"].items())
            area = round(sites * 0.46 * 2.72, 4)
            self.assertEqual(area, row["boundary_area_um2"])
            self.assertEqual(row["cell_area_um2"], round(core["cell_area_um2"] + area, 4))
            self.assertEqual(sum(row["hd_cells"].values()), row["added"])
            self.assertEqual(core["instances"] + row["added"], row["cells"])

    @unittest.skipUnless(os.environ.get("SKY130HD"), "set SKY130HD to check the pinned Liberty files")
    def test_clock_limits(self):
        for key, table in read(HERE / "clock_limits.json").items():
            self.assertEqual(table, clocking.extract(Path(os.environ["SKY130HD"]), key))

    def run_report(self, folder, record):
        path = folder / record["path"]
        data = (path / "results.json").read_bytes()
        self.assertEqual(sha256(data).hexdigest(), record["results_sha256"])
        r = json.loads(data)
        annotation = r["annotation"]
        if annotation["mode"] == "extracted":
            route = read(HERE / "evidence" / "routes" / (r["name"] + ".json"))
            self.assertEqual(route["router_violations"], 0)
            self.assertEqual(annotation["output_load_ff"], 6)
            self.assertEqual(
                {k: v for k, v in annotation.items() if k != "output_load_ff"}, route["annotation"]
            )
        for key in (
            "cycles",
            "read_delay_ps",
            "read_ps",
            "passed",
            "errors",
            "graph_sha256",
            "samples_sha256",
            "deck_sha256",
        ):
            self.assertEqual(r[key], record[key])
        period = r["source"]["period_ps"]
        self.assertEqual(period, record["period_ps"])
        self.assertEqual(
            r["data_offset_ps"], record.get("phase_ps", bench.default_phase(r["corner"], period))
        )
        if "qualified" in record:
            self.assertEqual(schedule.qualify(dict(record), r, True), record["qualified"])
        if "transition_bounds" in record:
            self.assertEqual(schedule.windows(r, record["transition_bounds"]), record["period_ranges"])
        self.constraints(path, r)
        return r

    def constraints(self, path, r):
        count = r["coverage"]["receivers"]
        period = r["source"]["period_ps"]
        self.assertEqual(r["read_ps"], period * r["cycles"] + r["read_delay_ps"])
        self.assertEqual(r["high_ps"], period // 2)
        self.assertEqual(r["launch"], limits.launch(r["corner"], r["input"], period))
        drivers = r["drivers"]
        self.assertEqual(drivers["limits"], read(HERE / "clock_limits.json")[r["corner"]])
        self.assertEqual(set(drivers["groups"]), set(clocking.STAGES))
        self.assertEqual(drivers["groups"]["capture"]["sinks"]["pins"], count)
        self.assertEqual(
            drivers["groups"]["launch"]["sinks"]["pins"], r["cells"][interface.HD + "dlxtn_1"]
        )
        self.assertTrue(drivers["passed"])
        self.assertFalse(drivers["failures"])
        payload = (path / "pins.json").read_bytes()
        self.assertEqual(r["events_sha256"], sha256(payload).hexdigest())
        bits = range(count)
        d = dict(
            r,
            capture_q=[f"out{i}" for i in bits],
            capture_clocks=[f"pin_xout{i}_clk" for i in bits],
            pins=dict(
                q=[f"pin_xout{i}_d" for i in bits],
                outputs=[[f"pin_xrx{i}_one", f"pin_xrx{i}_zero"] for i in bits],
            ),
        )
        if "output" in r:
            self.assertEqual(check.capture(d, json.loads(payload)), r["output"])
            self.assertEqual(registered.capture_failure(r["output"]), r["errors"].get("capture"))
        else:
            with self.assertRaises(ValueError) as err:
                check.capture(d, json.loads(payload))
            self.assertEqual(str(err.exception), r["errors"]["capture"])
        self.assertEqual(r["passed"], not r["errors"])
        if r["passed"]:
            self.assertTrue(r["launch"]["passed"])
            self.assertTrue(r["output"]["passed"])
            self.assertGreater(r["tail"]["quiet_ps"], 0)
            self.assertEqual(len(r["port_samples"]), 3)
            for samples in r["port_samples"]:
                self.assertEqual(len(samples), r["useful"])
                self.assertFalse(any(s["bad_bits"] for s in samples))
            for group in r["quality"].values():
                self.assertEqual(group["observed_rises"], group["expected_rises"])
                self.assertGreaterEqual(group["min_peak"]["volts"], round(r["supply_v"] * 0.9, 5))
                self.assertLess(group["max_reset"]["volts"], round(r["supply_v"] * 0.1, 5))

    def burst(self, report, rows):
        expected = [tuple(int(x, 16) for x in line.split()) for line in rows.splitlines()]
        actual = list(zip(report["source"]["words"], report["expected"], strict=True))
        self.assertEqual(actual[: report["useful"]], expected)
        self.assertEqual(actual[report["useful"] :], [expected[-1]] * 3)

    def replay(self, name):
        folder = HERE / "evidence" / name
        plan = read(folder / "schedule.json")
        trials = [self.run_report(folder, record) for record in plan["trials"]]
        self.assertFalse(any(r.get("qualified", r["passed"]) for r in plan["trials"][:-1]))
        if plan["selected"]:
            frozen = folder / "frozen.json"
            self.assertEqual(sha256(frozen.read_bytes()).hexdigest(), plan["frozen_sha256"])
            lock = read(frozen)
            self.assertEqual(lock["schedule"], plan["selected"])
            self.assertEqual(lock["training"], plan["trials"][-1])
            self.assertEqual(lock["annotation"], trials[-1]["annotation"])
            self.assertTrue(trials[-1]["passed"])
            later = self.run_report(folder, plan["holdout"])
            for key, value in plan["selected"].items():
                self.assertEqual(value, plan["holdout"][key])
            for key in ("annotation", "cells", "includes_sha256", "graph_sha256"):
                self.assertEqual(trials[-1][key], later[key])
            self.assertFalse(set(trials[-1]["source"]["words"]) & set(later["source"]["words"]))
            if plan.get("balance"):
                train, fresh = bursts.vectors(later["name"])
                for report in [*trials, later]:
                    self.burst(report, fresh if report is later else train)
            self.assertEqual(plan["passed"], plan["holdout"].get("qualified", later["passed"]))
        else:
            self.assertFalse(plan["passed"])
            self.assertIsNone(plan["holdout"])
        return plan, trials

    def test_adder_estimates(self):
        plan, runs = self.replay("estimated-add8")
        self.assertTrue(plan["passed"])
        self.assertEqual(runs[0]["output"]["margin_ps"]["setup"], -1.199)
        self.assertEqual(plan["selected"], schedule.setting(730, 2))

    def test_hamming_transfer_failure(self):
        plan, runs = self.replay("routed-small_hd")
        self.assertFalse(plan["passed"])
        self.assertTrue(runs[-1]["passed"])
        self.assertEqual(plan["selected"], schedule.setting(675, 2))
        self.assertEqual(plan["holdout"]["errors"], {"input": "negative launch margin"})
        later = read(HERE / "evidence/routed-small_hd/holdout/results.json")
        self.assertEqual(later["launch"]["slack_ps"]["tx_pre"], -3.620)

    def test_routed_adder(self):
        plan, runs = self.replay("routed-add8")
        self.assertTrue(plan["passed"])
        self.assertEqual(runs[0]["output"]["margin_ps"]["setup"], -110.504)
        self.assertEqual(plan["selected"], schedule.setting(785, 2))

    def test_balanced_adder(self):
        plan, runs = self.replay("estimated-add8-balanced")
        self.assertTrue(plan["passed"])
        self.assertEqual(runs[0]["output"]["margin_ps"]["setup"], -1.199)
        self.assertEqual(plan["selected"], schedule.setting(730, 2, phase_ps=-235))

    def test_balanced_hamming(self):
        plan, runs = self.replay("routed-small_hd-balanced")
        self.assertTrue(plan["passed"])
        self.assertIn("capture", runs[0]["errors"])
        self.assertEqual(plan["selected"], schedule.setting(650, 2, phase_ps=-185))
        prior = read(HERE / "evidence/routed-small_hd/holdout/results.json")
        path = HERE / "evidence/routed-small_hd-balanced/prior-inputs"
        regression = self.frozen_run(path, runs[-1])
        self.assertEqual(regression["source"]["words"], prior["source"]["words"])
        self.assertEqual(regression["expected"], prior["expected"])
        self.assertEqual(regression["launch"]["slack_ps"]["tx_pre"], 41.215)
        toggles = self.frozen_run(path.parent / "transitions", runs[-1])
        self.burst(toggles, bursts.transitions(toggles["name"]))
        self.assertEqual(toggles["output"]["margin_ps"]["hold"], 26.141)

    def frozen_run(self, path, training):
        report = read(path / "results.json")
        for key in (
            "annotation",
            "cells",
            "includes_sha256",
            "graph_sha256",
            "cycles",
            "read_delay_ps",
            "read_ps",
            "data_offset_ps",
            "high_ps",
            "corner",
        ):
            self.assertEqual(report[key], training[key])
        self.assertEqual(report["source"]["period_ps"], training["source"]["period_ps"])
        self.constraints(path, report)
        self.assertTrue(
            schedule.qualify(
                {"passed": report["passed"], "period_ps": report["source"]["period_ps"]}, report, True
            )
        )
        return report


if __name__ == "__main__":
    unittest.main()
