"""Check inset load sweeps, branch selection and the replayed gap controls."""

from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.lean_fitted import archive, gap, measure


class CharacterizationTest(unittest.TestCase):
    def test_short_and_and_majority(self):
        pins = [[100,230], [170,330], [145,290]]
        self.assertEqual(measure.branch("sand", 0, pins[:2]), (100,230))
        self.assertEqual(measure.branch("sand", 1, pins[:2]), (170,330))
        self.assertEqual(measure.branch("sand", 3, pins[:2]), (170,230))
        self.assertEqual(measure.branch("smaj", 7, pins), (145,230))
        self.assertEqual(measure.branch("smaj", 6, pins), (170,290))
        self.assertEqual(measure.branch("sxor3", 6, pins), (170,230))

    def test_tables(self):
        for name, held, total, accepted in (("tt",False,7605,7048), ("holdout",True,1690,1690)):
            data = json.loads((measure.HERE / f"{name}.json").read_bytes())
            records = archive.check(data, held)
            self.assertEqual(total, sum(s["events"] for s in records.values()))
            self.assertEqual(accepted, sum(s["accepted"] for s in records.values()))
            self.assertEqual(records["sxor3"]["missing"], 0 if held else 2)

    def test_low_rail_continuity(self):
        self.assertEqual(gap.low_runs([0,2,4,6,8],0,5,[0,.1,.3,.01,0],[0]*5),[2,2])

    def test_loaded_replay(self):
        d = gap.drive(gap.circuit("cut2",480),70)
        raw = gap.WAVEFORMS.read_bytes()
        signals = json.loads(raw)
        self.assertEqual(sha256(d["deck"].encode()).hexdigest(), signals["deck_sha256"])
        source = gap.HERE.parent / "lean/traces" / (gap.SOURCE.name+".json")
        connected = json.loads(source.read_bytes())
        for key in ("deck_sha256", "samples_sha256"):
            self.assertEqual(connected[key], signals[key])
        self.assertEqual(sum(row["comparisons"] for row in signals["levels"]),6120)
        self.assertEqual(signals["gate"],779)
        self.assertEqual(signals["min_gap_ps"],120.599)
        report = json.loads((gap.HERE/"gap.json").read_bytes())
        self.assertEqual(report["inputs_sha256"],sha256(raw).hexdigest())
        self.assertEqual(report["cells"],gap.cone(d["graph"])[0])
        self.assertEqual(len(report["cells"]),27)
        self.assertEqual(len(signals["microvolts"]),57)
        for case, row in zip(gap.CASES,report["trials"],strict=True):
            text, _ = gap.make_deck(d,signals,case)
            self.assertEqual(sha256(text.encode()).hexdigest(),row["deck_sha256"])
            self.assertEqual(case,(row["advance_ps"],row["input_cut_ps"],row["tap_cut_ps"]))
            for record in row["gates"].values():
                witness = record["first_ready"]
                if witness:
                    self.assertLess(max(witness["outs_v"]),.18)
                    self.assertGreater(min(witness["drains_v"]),1.62)
                    self.assertEqual(round(record["next_enable_ps"]-witness["time_ps"],3),
                                     record["ready_to_enable_ps"])
                self.assertEqual(record["reset_before_enable"],
                                 bool(witness and witness["time_ps"] < record["next_enable_ps"]))
        rows = report["trials"]
        margins = [r["gates"]["779"]["ready_to_enable_ps"] for r in rows]
        self.assertEqual(margins[:4], [31.483,11.483,-8.517,None])
        self.assertEqual(margins[-2:], [28.083,None])
        self.assertLess(max(map(abs,rows[0]["rise_error_ps"])),.63)
        self.assertTrue(all(not r["wrong_rails"] and not r["no_return_low"] for r in rows[:5]))
        self.assertEqual(len(rows[5]["no_return_low"]),3)
        self.assertEqual(rows[6]["wrong_rails"],[1209,1221])
        self.assertEqual(len(rows[6]["failed_pulses"]["1209"]),7)
        self.assertEqual(rows[7]["wrong_rails"],[1221])
        self.assertEqual(len(rows[8]["receiver_edges"]["q27"]["rise_ps"]),1)


if __name__ == "__main__":
    unittest.main()
