import unittest

from compare import HERE, compute, completions, gate_ok, lane, provision, qualify, read, target


class StreamTests(unittest.TestCase):
    def test_empty_and_exact_integer_thresholds(self):
        x = lane("a", 10, 100, 2)
        self.assertEqual(provision([x], 50)["homogeneous"]["lanes"], 2)
        self.assertEqual(provision([x], 49)["homogeneous"]["lanes"], 3)
        with self.assertRaises(ValueError):
            provision([x], 0)

    def test_mixed_and_batch(self):
        a, b = lane("a", 4, 12, 2), lane("b", 6, 6, 3)
        x = provision([a, b], 4)
        self.assertEqual(x["mixed"]["lanes"], {"a": 1, "b": 1})
        self.assertEqual(x["homogeneous"]["area_um2"], 12)
        self.assertEqual(list(completions([a, b], 4)), [18, 24, 24, 30])
        q = target([a, b], 10, 3, [1, 3])["bursts"]
        self.assertEqual(q[1]["last_capture_ps"], 24)
        self.assertEqual(q[1]["candidate_clocks"], 6)
        self.assertEqual(q[1]["candidate_strict_max_ps"], 4)

    def test_exact_floor_and_capture_coverage(self):
        d = read(HERE.parent / "gate/results/pareto_pipe2d_floor.json")
        c = next(iter(d["cases"].values()))
        widths = d["stage_widths"]
        self.assertTrue(gate_ok(c, widths, c["period_ps"]))
        self.assertFalse(gate_ok(c, widths, c["period_ps"]+1))
        c["midpoints"][0]["captures"] -= 1
        self.assertFalse(gate_ok(c, widths, c["period_ps"]))

    def test_stress_veto(self):
        a = dict(name="x", period_ps=10, passed=True, stress=False, accepted=6,
                 observation_ps=60, pj_per_input=1)
        b = dict(a, stress=True, passed=False)
        qualify([a, b])
        self.assertEqual(a["credited_results"], 0)
        self.assertIsNone(a["sample_pj_per_result"])
        b["passed"] = True
        qualify([a, b])
        self.assertEqual(a["credited_results"], 6)

    def test_bound_inputs(self):
        d = compute()
        self.assertEqual(read(HERE / "results.json"), d)
        for p in d["electrical"]["samples"]:
            if (p["name"], p["period_ps"]) in (("surf_tile", 624), ("pipe6", 1379)):
                self.assertEqual(p["qualification"], "rejected")
            self.assertEqual(p["clocks"], p["accepted"] + p["dummy_clocks"])
