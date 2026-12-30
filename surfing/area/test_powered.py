"""Offline checks for area scope, site rounding and mixed-height DEF placement."""

from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.area import powered
from surfing.area.def_counts import placement
from surfing.area.fanout import load
from surfing.area.local import views


class TestPowered(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = load("area/powered.json")

    def test_replay(self):
        self.assertEqual(powered.report(), self.data)

    def test_scopes(self):
        designs = self.data["designs"]
        held = designs["held"]["occupied_um2"]
        self.assertAlmostEqual(held + 2220.88, designs["common"]["occupied_um2"])
        self.assertAlmostEqual(held + 5014.8096, designs["registered"]["occupied_um2"])
        self.assertNotIn("rows_um2", designs["common"])
        self.assertEqual(sum(self.data["registered_counts"].values()), 324)
        for row in designs.values():
            self.assertAlmostEqual(sum(row["by_group_um2"].values()), row["occupied_um2"])
            for name, ref in self.data["controls"].items():
                for field, prefix in (("occupied", ""), ("rows", "rows_"), ("die", "die_")):
                    key = field+"_um2"
                    if key in row:
                        self.assertAlmostEqual(row[prefix+"parity_period_ps"][name],
                                               ref["period_ps"]*ref[key]/row[key], delta=.000051)

    def test_site_thresholds(self):
        tile = self.data["designs"]["registered"]
        for period, target in self.data["targets"]["pipe8"].items():
            excess = tile["excess_um2"]["pipe8"][period]
            count = target["double_sites"]
            self.assertGreaterEqual(round(count*2.5024, 4), excess)
            if count:
                self.assertLess(round((count-1)*2.5024, 4), excess)
        self.assertEqual(self.data["targets"]["pipe8"]["680"]["double_sites"], 2321)
        self.assertEqual(self.data["targets"]["pipe8"]["650"]["max_full_adder_sites"], 35)

    def test_single_assist_adder(self):
        # def_counts checks that both gates in 156 pairs use the same timing leaf.
        tight = views("autocell/tight")
        shared = views("shared_arith/shared")
        self.assertFalse(load("shared_arith/shared.json")["abutment"]["items"])
        saved = (tight["smaj"] + tight["sxor3"] - shared["sfa"])*2.5024
        tile = self.data["designs"]["registered"]["occupied_um2"]
        self.assertAlmostEqual(tile-156*saved, 53551.36)
        self.assertAlmostEqual(tile-216*saved, 51899.776)

    def test_folded_views(self):
        tight = views("autocell/tight")
        folded = views("cell_shrink/folded")
        verification = load("cell_shrink/folded.json")
        self.assertEqual(verification["schematic_sha256"], load("autocell/tight.json")["schematic_sha256"])
        self.assertEqual(verification["abutment"]["items"], 0)
        self.assertEqual(verification["abutment"]["instances"], 20)
        counts = load("area/registered_def.json")["counts"]
        sites = sum((tight[k]-folded[k])*counts[k] for k in tight)
        self.assertEqual(sites, 2984)
        self.assertEqual(folded["smaj"]+folded["sxor3"], views("shared_arith/shared")["sfa"])
        area = self.data["designs"]["registered"]["occupied_um2"]-sites*2.5024
        self.assertAlmostEqual(area, 50378.3168)
        self.assertAlmostEqual(self.data["controls"]["pipe8"]["product_um2_ps"]/area, 702.39, places=2)

    def test_mixed_rows(self):
        rows = """UNITS DISTANCE MICRONS 1000 ;
DIEAREA ( 0 0 ) ( 12000 12000 ) ;
ROW R1 unithddbl 0 2720 FS DO 8 BY 1 STEP 460 0 ;
ROW R0 unithd 0 0 N DO 8 BY 1 STEP 460 0 ;
COMPONENTS 3 ;
- a sky130_fd_sc_hd__inv_1 + FIXED ( 0 0 ) N ;
- b relay + FIXED ( 0 2720 ) FS ;
- c relay + FIXED ( 1840 2720 ) FS ;
END COMPONENTS
"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"mixed.def"
            path.write_text(rows)
            found = placement(path, {"inv_1":3}, {"relay":4})
            self.assertAlmostEqual(found["rows_um2"], 24*1.2512)
            self.assertEqual(found["counts"]["relay"], 2)
            path.write_text(rows.replace("1840", "1380"))
            with self.assertRaisesRegex(ValueError, "Overlapping"):
                placement(path, {"inv_1":3}, {"relay":4})
