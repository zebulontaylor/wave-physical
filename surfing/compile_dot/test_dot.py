"""Check archived burst coverage against regenerated SKY130 decks and inventories."""

from hashlib import sha256
import json
from pathlib import Path
import unittest

from surfing.compile.area import inventory
from surfing.compile.emit import design, layout, metadata, vectors


HERE = Path(__file__).resolve().parent


def report(name):
    return json.loads((HERE / "evidence" / f"{name}.json").read_text())


class CompiledDot(unittest.TestCase):
    def test_mapping(self):
        selection = report("mapping")
        selected, = (row for row in selection["candidates"] if row["status"] == "selected")
        area = report("area")[1]
        self.assertEqual(selected["key"], "arithmetic.word.relay")
        self.assertEqual(selected["graph_sha256"], area["graph_sha256"])
        self.assertEqual(selected["cell_area_um2"], area["cell_area_um2"])
        self.assertEqual(selected["rank"], min(row["rank"] for row in selection["candidates"]))
        self.assertEqual(selection["lef_sha256"], area["lef_sha256"])
        timing = report("selection")
        attempt, = timing["attempts"]
        self.assertTrue(attempt["check"]["ok"])
        self.assertEqual(attempt["samples_sha256"], report("auto720")["samples_sha256"])
        self.assertEqual(timing["code"] * 720 / 64, report("auto_holdout720")["read_ps"])
        summary = report("summary")
        self.assertEqual(summary["graph_sha256"], area["graph_sha256"])
        for key, name in (("training", "auto720"), ("holdout", "auto_holdout720")):
            body = (HERE / "evidence" / f"{name}.json").read_bytes()
            self.assertEqual(sha256(body).hexdigest(), summary[key]["results_sha256"])

    def test_bursts(self):
        sources = [vectors(HERE / name) for name in ("dot4_wave.hex", "dot4_wave_holdout.hex")]
        self.assertTrue(set(x for x, _ in sources[0]).isdisjoint(x for x, _ in sources[1]))
        cases = [("dot4_wave", "tt720", "holdout720", 185),
                 ("automatic", "auto720", "auto_holdout720", 176)]
        for index, (graph, first, second, code) in enumerate(cases):
            g = json.loads((HERE / f"{graph}.json").read_text())
            area = report("area")[index]
            self.assertEqual(inventory(g), area)
            for i, name in enumerate((first, second)):
                with self.subTest(burst=name):
                    r = report(name)
                    d = layout(design(g, sources[i], high_ps=360 if index else None, tail_cycles=6))
                    meta = metadata(d)
                    for key in ("source", "expected", "corner", "supply_v", "temperature_c",
                                "step_ps", "data_offset_ps", "graph_sha256", "deck_sha256"):
                        self.assertEqual(meta[key], r[key])
                    for file, body in d["cell_files"].items():
                        self.assertEqual(sha256(body.encode()).hexdigest(), r["includes_sha256"][file])
                    self.assertEqual(area["counts"], r["cells"])
                    self.assertEqual(r["verdict"], "pass")
                    self.assertEqual(r["errors"], {})
                    self.assertEqual(r["coverage"]["driver_events"], 6 * (area["gates"] + 32))
                    self.assertEqual(r["coverage"]["q_bits"], 60)
                    self.assertEqual(len(r["overlap"]), 5)
                    for record in r["overlap"]:
                        self.assertGreater(record["before_first_old_output_ps"], 0)
                        self.assertGreater(record["old_arithmetic_high"], 0)
                    for metric in r["inputs_at_half_supply"].values():
                        self.assertGreater(metric["ps"], 0)
                    self.assertEqual(r["q"]["fixed"], bool(i))
                    if i:
                        self.assertEqual(r["read_ps"], code * 720 / 64)
                    self.assertGreaterEqual(min(r["q"]["margin_ps"]), 20)
                    self.assertEqual([int(row["high"], 16) for row in r["q"]["samples"]],
                                     r["expected"])
