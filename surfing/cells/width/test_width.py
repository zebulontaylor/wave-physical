"""Check the saved crossing measurements without running SPICE or the timing model."""

from collections import defaultdict
import csv
from hashlib import sha256
import json
import unittest

from collect import COLUMNS, FILES, compare, digest, summary
from measure import enabling, group, intersect, reset_time, valid_offsets
from run import CASES, CORNERS, HERE, MODES, OUTPUTS, SELECTED, SKEW_PS, netlist, sweep


def read_rows():
    by_run = defaultdict(list)
    with (HERE/"samples.csv").open(newline="") as stream:
        reader = csv.DictReader(stream)
        if tuple(reader.fieldnames) != COLUMNS:
            raise ValueError("unexpected sample columns")
        for row in reader:
            key = row.pop("case"), row.pop("mode")
            errors = row.pop("errors").split()
            event = {k: float(v) if v else None for k, v in row.items()}
            by_run[key].append(dict(event, errors=errors))
    return by_run


def subcircuit(text, name):
    return text.split(".subckt "+name+" ", 1)[1].split(".ends", 1)[0]


class Stimulus(unittest.TestCase):
    def test_width_change(self):
        before = (HERE.parent/"dual.spice").read_text()
        after = (HERE/"width.spice").read_text()
        for name in ("sbuf", "sxor"):
            cell = subcircuit(before, name).replace(" srail", " wrail")
            self.assertEqual(cell, subcircuit(after, "w"+name))
        rail = subcircuit(before, "srail")
        rail = rail.replace("Xr3 r2 r3 vdd inv",
                            "Xr3n r3 r2 0 ndev w=0.55\nXr3p r3 r2 vdd pdev w=0.42")
        rail = rail.replace("Xr4 r3 pre vdd inv", "Xr4 r3 pre vdd inv wn=1.25")
        self.assertEqual(rail, subcircuit(after, "wrail"))

    def test_missing_pulse(self):
        late = (25, 7, 1)
        early = (4, 2, 1)
        self.assertEqual(group([early, late], [0, 10, 20, 40]), [[early], [], [late]])
        with self.assertRaises(ValueError):
            group([early, late], [0, 10, 20])
        self.assertEqual(enabling([early, late, None], "smaj", 1), (25, -19))
        self.assertEqual(enabling([early, None], "sxor", 1), (None, None))

    def test_valid_samples(self):
        t = [0, 10, 20, 30, 40]
        q = [0, 0, 1, 1, 1]
        self.assertEqual(valid_offsets(t, q, 1, 1, 15, 30), [(5,15)])
        self.assertEqual(valid_offsets(t, q, 0, 1, 15, 30), [(-15,-5)])
        self.assertEqual(intersect([(5,15)], [(-15,-5)]), [])
        self.assertEqual(intersect([(5,15)], [(8,16)]), [(8,15)])

    def test_late_reset(self):
        c = CORNERS["tt"]
        t = list(range(8))
        low = [[0, 1, 1, 1, 1, 1, 0, 0]]
        high = [[c.volts]*len(t)]
        ready, ok = reset_time(t, high, low, c, 0, 4, 0, 7)
        self.assertEqual((ready, ok), (5+c.step, True))
        _, ok = reset_time(t, high, low, c, 0, 4, 0, 6)
        self.assertFalse(ok)

    def test_arithmetic(self):
        fixtures = json.loads((HERE/"fixture.json").read_text())
        self.assertEqual(fixtures.keys(), CASES.keys())
        for case, data in fixtures.items():
            self.assertEqual(data["target"]["active_pins"], [1604,1602])
            self.assertEqual(data["target"]["pattern"], "100")
            self.assertEqual(data["pins"], [1495,1497,1550,1552,1605,1606])
            gates = {n["id"]: n for n in data["cells"]}
            self.assertEqual(len(gates), 17)
            self.assertEqual(gates[1649]["args"], [1603,1604,1602])
            self.assertEqual([i for i in gates if 1604 in gates[i]["args"]], [1648,1649])
            self.assertTrue(all(gates[i]["op"] in ("sbuf", "sxor") for i in SELECTED))
            for word, frame in zip(data["words"], data["records"], strict=True):
                active = {int(k): v[0] for k, v in frame["events"].items()}
                for i, node in gates.items():
                    args = [active[k] for k in node["args"]]
                    bit = {"sbuf": args[0], "sxor": sum(args)%2, "sand": all(args),
                           "smaj": sum(args) >= 2}[node["op"]]
                    self.assertEqual(active[i], bit)
                dot = sum(((word >> j) & 15) * ((word >> (32+j)) & 15) for j in range(0, 16, 4))
                for i, k in zip(OUTPUTS, (8,7,9), strict=True):
                    self.assertEqual(active[i], (dot >> k) & 1)
            if case not in CORNERS:
                nominal = fixtures["nominal"]
                self.assertEqual(data["period_ps"], 2450)
                self.assertEqual(data["words"], nominal["words"])
                self.assertEqual([x["taps"] for x in data["records"]],
                                 [x["taps"] for x in nominal["records"]])


class Transients(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((HERE/"results.json").read_text())
        cls.fixtures = json.loads((HERE/"fixture.json").read_text())
        cls.runs = read_rows()

    def test_archive(self):
        self.assertEqual(self.report["model_revision"], sweep.REV)
        self.assertEqual(self.report["source_sha256"], {p: digest(HERE/p) for p in FILES})
        for key in ("fixture.json","samples.csv"):
            self.assertEqual(digest(HERE/key), self.report[key.split(".")[0]+"_sha256"])
        self.assertEqual(self.report["widened"], {m: list(ids) for m, ids in MODES.items()})
        self.assertEqual(self.report["skew_ps"], json.loads(json.dumps(SKEW_PS)))
        self.assertEqual(set(self.runs), {(c,m) for c, ms in CASES.items() for m in ms})
        for (case, mode), rows in self.runs.items():
            data = self.fixtures[case]
            info = self.report["cases"][case][mode]
            for key, value in summary(rows).items():
                self.assertEqual(value, info[key])
            self.assertEqual(len(info["reset_overruns"]), info["reset_warnings"])
            misses = [[x["gate"], x["launch"]] for x in info["aperture"]["misses"]]
            self.assertEqual(misses, info["wrong_reads"])
            for late in info["reset_overruns"]:
                self.assertGreaterEqual(late["overrun_ps"], 0)
            if not info["wrong_reads"]:
                self.assertTrue(any(a <= 0 <= b for a, b in info["aperture"]["common_ps"]))
            design, _ = netlist(case, mode, data)
            self.assertEqual(sha256(design.encode()).hexdigest(), info["deck_sha256"])
            self.assertEqual([(r["gate"], r["launch"], r["bit"]) for r in rows],
                             [(n["id"],j,f["events"][str(n["id"])][0]) for n in data["cells"]
                              for j, f in enumerate(data["records"])])
            for r in rows:
                self.assertEqual(r["peak"] < .9, "low_peak" in r["errors"])
                self.assertEqual(r["quiet"] >= .5, "false_rail" in r["errors"])
                self.assertEqual(r["ready_ps"] <= 0, "reset" in r["errors"])
                self.assertEqual(r["rise_ps"] is None, "wrong_pulses" in r["errors"])
                if r["gate"] in OUTPUTS:
                    self.assertEqual(r["stored"] != r["bit"], "storage" in r["errors"])
                if not r["errors"]:
                    self.assertTrue(0 < r["width_ps"] < r["recovery_ps"])

    def test_upstream_variation(self):
        case = self.report["cases"]["strong"]
        self.assertEqual(case["base"]["wrong_reads"], [[1740, 3]])
        self.assertEqual(case["base"]["aperture"]["common_ps"], [])
        self.assertEqual(case["base"]["pulse_errors"], 6)
        self.assertEqual(case["selected"]["failed_events"], 0)
        self.assertEqual(case["single"]["failed_events"], 0)
        self.assertGreater(case["single"]["ready_min_ps"], case["selected"]["ready_min_ps"])
        self.assertLess(case["single"]["vdd"]["total_pj"], case["selected"]["vdd"]["total_pj"])
        for mode in ("extracted_base", "extracted_selected"):
            self.assertEqual(case[mode]["pulse_errors"], 0)
            self.assertEqual(case[mode]["wrong_reads"], [[1740, 2], [1740, 3], [1751, 1]])
            self.assertGreater(case[mode]["aperture"]["common_ps"][0][0], 0)
        self.assertEqual(case["extracted_base"]["reset_warnings"], 0)
        self.assertEqual(case["extracted_single"]["reset_warnings"], 0)
        for mode in ("extracted_sense2", "extracted_selected_sense2", "extracted_single_sense2"):
            self.assertEqual(case[mode]["wrong_reads"], [[1740, 3], [1751, 1]])
            self.assertTrue(0 < case[mode]["aperture"]["common_ps"][0][0] < 60)
        self.assertEqual(case["extracted_selected"]["reset_warnings"], 6)
        for miss in case["extracted_selected"]["reset_overruns"]:
            self.assertGreater(miss["before_next_trigger_ps"], 0)

    def test_read_limits(self):
        nominal = self.report["cases"]["nominal"]
        self.assertEqual(nominal["extracted_base"]["failed_events"], 0)
        self.assertEqual(nominal["extracted_selected"]["wrong_reads"], [[1751, 1]])
        miss, = nominal["extracted_selected"]["aperture"]["misses"]
        self.assertLess(miss["samples"][0], .9)
        self.assertGreater(miss["interpolated"], .9)
        for mode in ("extracted_sense2", "extracted_selected_sense2"):
            self.assertFalse(nominal[mode]["wrong_reads"])
        seven = self.report["cases"]["seven"]
        self.assertEqual(seven["base"]["failed_events"], 0)
        self.assertEqual(seven["selected"]["failed_events"], 0)
        for name in ("nominal", "seven", "strong"):
            case = self.report["cases"][name]
            for mode, delay in (("extracted_base", 124), ("extracted_sense2", 60)):
                self.assertFalse(case[mode]["pulse_errors"])
                self.assertFalse(case[mode]["reset_warnings"])
                self.assertTrue(any(a < delay < b for a, b in case[mode]["aperture"]["common_ps"]))

    def test_recovery(self):
        goals = {"tt": 30, "ff": 20, "ss": 45}
        for corner in CORNERS:
            record = self.report["cases"][corner]
            for mode in ("base", "wide", "selected", "skew_selected"):
                self.assertEqual(record[mode]["failed_events"], 0)
            for mode in ("wide","selected"):
                delta = compare(self.runs[corner,"base"], self.runs[corner,mode], MODES[mode])
                self.assertEqual(delta, record[mode]["changes"])
                self.assertLess(delta["added_recovery_per_added_high_max"], 1)
            self.assertGreaterEqual(record["wide"]["changes"]["width_gain_min_pct"], goals[corner])
            self.assertGreater(record["skew_base"]["failed_events"], 0)
            for before, after in zip(record["skew_base"]["majority_overlap_ps"],
                                     record["skew_selected"]["majority_overlap_ps"], strict=True):
                self.assertGreater(after, before)
        self.assertEqual(self.report["cases"]["ss"]["skew_base"]["wrong_reads"],
                         [[1751,3],[1751,6]])


if __name__ == "__main__":
    unittest.main()
