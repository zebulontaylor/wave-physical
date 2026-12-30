"""Independent arithmetic, age, timing and cost checks for registered controls."""

import hashlib
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from frontier import controls, eligible, benchmark, read
from products import source, power, quadratic
import deep
from prepare import depths, vectors, FIRST, END
from mux import conditions


class Arithmetic(unittest.TestCase):
    def test_quadratic_terms(self):
        for exponent in (3,5):
            rows = quadratic(exponent)
            for d in range(1024):
                value = sum((sum((d >> a) & (d >> b) & 1 for a,b in row) % 2) << i
                            for i,row in enumerate(rows))
                self.assertEqual(value,power(d,exponent))
                if exponent == 5:
                    self.assertEqual(power(power(d,3),exponent),power(d,15))

    def test_emitted_cuts(self):
        for name,row in read(HERE/"products.json").items():
            tag,group = name.split("_g")
            top,rtl = source(int(tag[3:]),int(group))
            self.assertEqual(top,row["top"])
            self.assertEqual(hashlib.sha256(rtl.encode()).hexdigest(),row["rtl_sha256"])
        for row in read(HERE/"deep.json"):
            rtl = deep.source(row["groups"])
            self.assertEqual(hashlib.sha256(rtl.encode()).hexdigest(),row["rtl_sha256"])

    def test_vectors(self):
        for n,top in [(40,"fec4"),(80,"fec8"),(10,"fec_pow3_wave"),(10,"fec_pow15_wave")]:
            data = vectors(n,top)
            self.assertEqual(len(data),10000)
            self.assertEqual(data[END:END+3],[data[END-1]]*3)
            self.assertEqual(len(set(data[FIRST:END])),8)
            if n == 10:
                self.assertEqual({x for x,_ in data},set(range(1024)))

    def test_age_mismatch(self):
        regs = dict(launches=["a"],middles=["b"],captures=["c"])
        cells = dict(a=("ff",dict(Q="x",D="data")),b=("ff",dict(Q="y",D="x")),
                     c=("ff",dict(Q="out",D="t")),f=("and",dict(A="y",B="y",X="t")))
        self.assertEqual(depths(regs,cells,2)["middle_stages"],[1])
        cells["f"][1]["A"] = "x"
        with self.assertRaisesRegex(ValueError,"age mismatch"):
            depths(regs,cells,2)

    def test_mux_select_polarity(self):
        for invert in (False,True):
            arcs = conditions(invert)
            self.assertEqual(len(arcs),4)
            for a0,a1 in ((0,1),(1,0)):
                sense = "positive_unate" if (a1 ^ invert) else "negative_unate"
                self.assertEqual(arcs["S",sense],f"A0 == 1'b{a0} && A1 == 1'b{a1}")


class Comparison(unittest.TestCase):
    def test_archives(self):
        results = controls()
        for name in ("fec4","fec8"):
            for tag in ("tt","ff","ss"):
                self.assertEqual({p["depth"] for p in results[name][tag]},{1,2})

    def test_ineligible_rows(self):
        for field,value in [("period_ps",100),("pulse_ps",99999),("hold_slack_ps",-1)]:
            record = read(HERE/"fec4d2.json")
            record["tradeoff"]["tt"][field] = value
            self.assertFalse(eligible(record,"tt"))
        record = read(HERE/"fec4d2.json")
        record["tradeoff"]["tt"]["gate"]["middle"][0]["captures"] -= 1
        self.assertFalse(eligible(record,"tt"))

    def test_mixed_lane_and_fill(self):
        data = benchmark(controls()["fec4"]["tt"],720,2,8146.5632)
        self.assertEqual(data["mixed"]["lanes"],{"fec4d1":1,"fec4d2":1})
        self.assertAlmostEqual(data["density_area_um2"],2793*1130/720)
        self.assertEqual(data["batches"][8]["capture_ps"],9*720)
        self.assertEqual(data["batches"][8]["active_edges"],10)
        self.assertEqual(data["batches"][8]["registered_capture_ps"],4520)


if __name__ == "__main__":
    unittest.main()
