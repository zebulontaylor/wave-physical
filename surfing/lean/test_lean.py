"""Rebuild the logic and the measured fixtures using only checked-in inputs."""

from collections import Counter
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from surfing.lean import archive, characterize, connected, duty, family, groups, phase
from surfing.tile.measure import graph
from surfing.tile.trace import events


def saved(name):
    return json.loads((family.HERE/name).read_bytes())


def signature(text):
    return sha256(text.encode()).hexdigest()


class CellTests(unittest.TestCase):
    def test_directed_pairs(self):
        for arity in (1, 2, 3):
            path = characterize.transitions(arity)
            self.assertCountEqual(zip(path,path[1:]),product(range(2**arity),repeat=2))

    def test_recharge(self):
        data = saved("transitions.json")
        files = family.cells(drawn="inset")
        for name, text in files.items():
            self.assertEqual(data["conditions"]["tt"][name], signature(text))
        checks, unassisted = 0, []
        for row in data["results"]:
            op = row["op"]
            deck, _, words, _ = characterize.create(
                op,row["corner"],row["load_ff"],row["phase_ps"],row["skew_ps"],
                width=row["width_ps_in"])
            self.assertEqual(signature(deck),row["deck_sha256"])
            self.assertEqual(row["words"],words)
            if row["phase_ps"] is None:
                unassisted.append((op,row["width_ps_in"],row["load_ff"],row["passed"]))
                continue
            checks += len(words)-1
            self.assertTrue(row["passed"])
            self.assertEqual(row["observed"], [characterize.expected(op,w) for w in words])
            self.assertLess(row["empty_tap_peak_v"],.9)
            self.assertLess(row["max_quiet_v"],.9)
            self.assertLessEqual(row["max_gap_v"],.18)
            self.assertGreaterEqual(row["min_peak_v"],1.62)
            self.assertGreaterEqual(row["min_precharge_v"],1.62)
        self.assertEqual(checks,1304)
        self.assertEqual(len(unassisted),12)
        for op,width,_,passed in unassisted:
            self.assertEqual(passed, op!="sxor3" or width==270)

    def test_duty(self):
        sweep = saved("duty.json")
        stimulus = sweep["stimulus"]
        nominal = saved(f'traces/{stimulus["source"]}.json')
        self.assertEqual(stimulus["samples_sha256"],nominal["samples_sha256"])
        values = {}
        for row in sweep["trials"]:
            width, drive = row["high_ps"],row["drive_um"]
            d = duty.probe(stimulus,width,drive)
            self.assertEqual(signature(d["deck"]),row["deck_sha256"])
            self.assertEqual(d["deck"].count("Xg"),len(duty.PINS))
            self.assertEqual(len(row["weak_leaf"]["peak_v"]),6)
            values[width,drive] = min(row["weak_leaf"]["peak_v"])
        self.assertEqual(len(values),6)
        self.assertLess(abs(values[220,1.15]-min(nominal["edges"]["f520"]["peak_v"])),.01)
        self.assertLess(values[220,1.15],1.62)
        self.assertGreater(values[240,1.15],1.62)
        self.assertGreater(values[220,.95],1.62)
        self.assertLess(values[255,.95],1.62)

    def test_assistance(self):
        study = saved("phase.json")
        self.assertEqual(study["bits"], phase.BITS)
        results = study["results"]
        for mode in phase.MODES:
            r = results[mode]
            early,nominal,late = r["trials"]
            for key,values in phase.residual(early,late).items():
                self.assertEqual(r[key],values)
            self.assertLess(max(map(max,r["tap_shift_ps"])),1)
            for trial,shift in zip((early,nominal,late),(-30,0,30),strict=True):
                deck = phase.deck(shift,study["load_ff"],study["input_center_ps"])
                self.assertEqual(signature(deck),trial["deck_sha256"])
                cell = phase.instrument(study["profile"],mode)
                self.assertEqual(signature(cell),trial["includes_sha256"]["buf.spice"])
                self.assertEqual(trial["passed"],mode!="tap_off")
                for l in trial["levels"]:
                    if mode != "tap_off":
                        self.assertTrue(l["passed"])
                        self.assertEqual(l["observed"],phase.BITS)
                    elif l["level"] == 3:
                        self.assertFalse(l["decoded"])
                energy = trial["energy_per_launch"]
                self.assertTrue(0<energy["overlap_pj"]<energy["precharge_pj"]<energy["total_pj"])
        on,control = (results[k]["data_shift_ps"] for k in ("on","boost_off"))
        self.assertEqual(on[0],[60.0]*6)
        self.assertLess(max(on[-1]),9)
        self.assertGreater(min(control[-1]),53)


class TileTests(unittest.TestCase):
    def test_restored_relays(self):
        original = connected.circuit("cut2",430)
        with_relays = connected.circuit("tail3",430)
        g = with_relays["graph"]
        self.assertEqual(connected.design.shorten(g),original["graph"])
        self.assertEqual(len(g["nodes"])-len(original["graph"]["nodes"]),16)
        levels = {n["id"]:n["level"] for n in g["nodes"]}
        self.assertEqual([levels[x] for x in g["outputs"]], [11,10,10,9,9,9,9,10,11,11]*4)
        for word in with_relays["source"]["words"]:
            bits = connected.measure.expected(g,word)
            actual = sum(bits[x]<<i for i,x in enumerate(g["outputs"]))
            self.assertEqual(actual,graph.reference("tile",word))
        trimmed = connected.circuit("tail3_w095",430)
        self.assertEqual(trimmed["graph"],g)
        self.assertEqual(with_relays["deck"].replace("inv wn=1.15","inv wn=0.95"),
                         trimmed["deck"])

    def test_groups(self):
        original = [[1300+i*20,1430+i*20] for i in range(10)]*4
        result = groups.groups(original,480,20,20)
        self.assertEqual(len(result["groups"]),2)
        self.assertEqual(result["groups"][0]["weights"],list(range(5)))
        self.assertEqual(groups.groups(original,480,179,38)["blocked_weights"],list(range(10)))

    def check_case(self, key, row):
        kind,profile,period,offset = archive.CASES[key]
        d = connected.circuit(kind,period)
        if offset is not None:
            d = connected.design.drive(d,offset)
        self.assertEqual(row["source"],d["source"])
        self.assertEqual(row["pins"],d["pins"])
        self.assertEqual(row["graph_sha256"],connected.fused.graph_hash(d["graph"]))
        self.assertEqual(row["inventory"],connected.inventory(d["deck"]))
        for name,text in connected.files(d,profile).items():
            expected = row["deck_sha256"] if name=="run.sp" else row["includes_sha256"][name]
            self.assertEqual(signature(text),expected)
        self.assertEqual(row["accepted"],row["passed"] and row["launch_guard_passed"])
        margins = row["input_margins"]["tx_10pct"]
        self.assertEqual(row["launch_guard_passed"], min(
            margins[k]["ps"] for k in ("ramp_end_to_rise","fall_to_next_ramp"))>0)
        if not row["passed"]:
            self.assertIn("failure",row)
            return
        self.assertGreaterEqual(min(row["guard_ps"]),20)
        self.assertFalse(row["data_gaps"]["missed_reset"])
        self.assertFalse(row["data_gaps"]["wrong_sequences"])
        target = [graph.reference(d["name"],word) for word in d["source"]["words"]]
        self.assertEqual([q["word"] for q in row["q"]],target)
        for bit,pair in enumerate(d["pins"]["outputs"]):
            pulses = events(pair,row["edges"])
            self.assertEqual([p[2] for p in pulses],[word>>bit & 1 for word in target])
            mark = row["output_timing"][f'f{d["graph"]["outputs"][bit]}']
            self.assertTrue(all(abs(p[0]-x)<=period/2
                                for p,x in zip(pulses,mark["rise_ps"],strict=True)))
        for read,word,root in zip(row["q"],target,row["edges"]["clk"]["rise_ps"],strict=True):
            stamp = root+period*row["read_cycles"]+row["read_shift_ps"]
            self.assertEqual(stamp,read["time_ps"])
            left,right = read["stable_ps"]
            self.assertTrue(left+20<=stamp<=right-20)
            for bit,pin in enumerate(d["pins"]["q"]):
                for tr in row["q_thresholds"][pin].values():
                    value = sum(t<stamp for t in tr["rise_ps"])-sum(t<stamp for t in tr["fall_ps"])
                    self.assertEqual(value,word>>bit & 1)
        for wave in row["overlap"]:
            self.assertGreater(wave["old_arithmetic_high"],0)
            self.assertGreater(wave["before_first_old_output_ps"],0)

    def test_limits(self):
        for name,report in saved("limits.json").items():
            r = saved(f"traces/{name}.json")
            self.assertEqual(report["samples_sha256"],r["samples_sha256"])
            weak = report["timing_minimum"]
            self.assertIn(weak["pin"],r["pins"]["leaves"][weak["level"]])
            self.assertEqual(weak["peak_v"],weak["crossings"]["peak_v"][weak["launch"]])
            self.assertAlmostEqual(weak["peak_v"],max(weak["voltage_v"]),delta=.000006)
            if r["passed"]:
                self.assertEqual(weak["below_target"],0)
                self.assertEqual(weak["peak_v"],min(x["min_fast_peak_v"] for x in r["levels"]))
            if "diagnostics" in report:
                missed = report["diagnostics"]
                self.assertEqual(r["data_gaps"]["wrong_sequences"],
                                 Counter(row["op"] for row in missed["wrong_outputs"]))
                self.assertTrue(all(x["minimum_v"] < 1.62 for x in missed["weak_timing_leaves"]))
            if "read_groups" not in report:
                continue
            windows = report["read_groups"]["bit_windows_ps"]
            for label in ("symmetric","dff_screen"):
                schedule = report["read_groups"][label]
                recomputed = groups.groups(windows,r["source"]["period_ps"],
                                           schedule["setup_ps"],schedule["hold_ps"])
                for key,value in recomputed.items():
                    self.assertEqual(value,schedule[key])
            if r.get("q"):
                point = r["read_cycles"]*r["source"]["period_ps"]+r["read_shift_ps"]
                self.assertEqual(report["latest_settle"]["from_ps"],point-r["guard_ps"][0])
                self.assertEqual(report["first_change"]["to_ps"],point+r["guard_ps"][1])
                self.assertEqual(max(a for a,_ in windows),point-r["guard_ps"][0])
                self.assertEqual(min(b for _,b in windows),point+r["guard_ps"][1])

    def test_controls(self):
        data = saved("results.json")
        self.assertEqual(set(data),set(archive.CASES))
        labels = {440:180,460:120,480:60}
        for period,shift in labels.items():
            stem = f"tail3_w095_inset_gds_tt_{period}_d70"
            self.assertFalse(data[stem]["accepted"])
            self.assertTrue(data[f"{stem}_s{shift}"]["accepted"])
        self.assertFalse(data["cut2_inset_gds_tt_480_d70_s40"]["accepted"])
        self.assertFalse(data["tail3_h240_inset_gds_tt_440_d70_s180"]["accepted"])
        self.assertTrue(data["cut2_inset_gds_tt_520_d70_s-60"]["accepted"])

    def test_edges(self):
        for key in saved("results.json"):
            with self.subTest(case=key):
                row = saved(f"traces/{key}.json")
                self.check_case(key,row)
                if row["read_shift_ps"]:
                    base = key.removesuffix(f'_s{row["read_shift_ps"]}')
                    original = saved(f"traces/{base}.json")
                    for field in ("source","edges","samples_sha256","deck_sha256"):
                        self.assertEqual(original[field],row[field])
        self.assertEqual(saved("results.json"),archive.aggregate())


if __name__ == "__main__":
    unittest.main()
