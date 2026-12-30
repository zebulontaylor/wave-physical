import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from gate.elastic.margins import fifo_margins, MODES, read, digest
from gate.elastic.prepare import TILES, CORNERS


class ElasticResults(unittest.TestCase):
    def test_matched_work_and_loaded_apertures(self):
        shared = HERE.parents[1] / "boundary"
        inputs = {name: read(shared / name) for name in ("results.json", "interface.json")}
        workloads = set()
        for name, (tile, periods) in TILES.items():
            folder = HERE / "results" / name
            transactions = read(folder / "transactions.json")
            margins = read(folder / "interface_margins.json")
            for source in inputs:
                self.assertEqual(digest(shared / source), margins["sha256"][source])
            for tag, period in zip(CORNERS, periods):
                corner = margins["corners"][tag]
                fifo, = (v["5"] for k, v in inputs["results.json"]["corners"].items()
                         if k.startswith(tag + "_"))
                pins = inputs["interface.json"][tile][tag]["5"]
                self.assertEqual(corner["loaded_fifo"], fifo_margins({"period_ps": period}, fifo, pins))
                self.assertGreater(corner["loaded_fifo"]["hold"]["hold_fs"], 0)
                self.assertGreater(corner["loaded_fifo"]["setup"]["setup_fs"], 0)
                self.assertGreater(min(corner["matched_protocol"].values()), 0)
                self.assertGreater(min(corner["bridge"].values()), 0)
                rows = transactions["corners"][tag]
                self.assertEqual(tuple(r["mode"] for r in rows), MODES)
                for row in rows:
                    workloads.add(row["workload_sha256"])
                    mode = row["mode"]
                    passed = mode == "falling" or (mode == "matched" and name == "elastic_cut")
                    self.assertEqual(row["correct"], passed)
                    self.assertEqual(row["mismatches"]["transfer"], 0 if passed else 20591)
                    self.assertEqual(corner["source"][mode]["hold_fs"]["hold_fs"] > 0, passed)
                    self.assertEqual(row["accepted"] - row["discarded"], row["delivered"])
                    if passed:
                        self.assertAlmostEqual(row["transfers_per_second"], 20591e12 / (26441 * period))
                    else:
                        self.assertIsNone(row["transfers_per_second"])
        self.assertEqual(len(workloads), 1)


if __name__ == "__main__":
    unittest.main()
