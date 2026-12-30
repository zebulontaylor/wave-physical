"""Offline checks for the generated libraries, including transistor and pin mapping."""

from collections import defaultdict
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from generate import EXAMPLES, compile_cell, example, main
from draw import HEIGHT, HERE, LAYOUT, SURF
from drawing import drawing
from views import access, checked_deck, directions, expected, macro
from build import digest
from compare import combine_parallel, flatten, read
from place import place


def hashed(text):
    return sha256(text.encode()).hexdigest()


class CompilerTest(unittest.TestCase):
    def check_netlist(self, placement, body, row):
        ports, params, instances = body
        self.assertEqual(ports, list(placement.ports))
        self.assertEqual(params, {})
        fets = [(tok, opts) for tok, opts in instances if tok[0].startswith("x")]
        self.assertEqual(row["drawn_fets"], len(fets))
        extracted = list(flatten({placement.name: (ports, params, fets)}, placement.name))
        schematic = [(model, length, width,
                      tuple("0" if n == "vss" and n not in ports else n for n in nets))
                     for model, length, width, nets in expected(placement)]
        self.assertCountEqual(combine_parallel(schematic), combine_parallel(extracted))
        nodes = {n for _, _, _, nets in extracted for n in nets}
        caps = defaultdict(Decimal)
        for tok, _ in instances:
            if tok[0].startswith("c"):
                _, a, b, value = tok
                self.assertTrue(value.endswith("f"))
                self.assertTrue({a, b} <= nodes)
                self.assertNotEqual(a, b)
                caps[a] += Decimal(value[:-1])
                caps[b] += Decimal(value[:-1])
        self.assertEqual({n: float(v) for n, v in caps.items()}, row["incident_wire_ff"])

    def check_library(self, key, path):
        source, tops = example(key)
        path.write_text(source)
        report = json.loads((HERE/f"{key}.json").read_text())
        self.assertEqual(report["profile"], key)
        self.assertEqual(report["schematic_sha256"], hashed(source))
        self.assertEqual(report["abutment"]["items"], 0)
        self.assertEqual(report["abutment"]["instances"], 4*len(tops))
        for name, value in report["layout_sha256"].items():
            self.assertEqual(value, digest(LAYOUT/name))
        for name, value in report["sha256"].items():
            self.assertEqual(value, digest(HERE/name))
        netlist = read((HERE/f"{key}.spice").read_text())
        self.assertEqual(set(tops), set(netlist))
        self.assertEqual(set(tops), set(report["cells"]))
        views = []
        for name, params in tops.items():
            row = report["cells"][name]
            placement, cell, index, stats, aligned = compile_cell(
                [path], name, params, pitch=report["pitch_nm"], paired=key == "narrow")
            self.assertEqual(row.get("complementary", False), aligned)
            self.assertEqual(row["placement_rank"], index)
            self.assertEqual(row["route"], stats)
            self.assertEqual(row["tcl_sha256"], hashed(cell.script()))
            preview = drawing(cell, placement, stats)
            ET.fromstring(preview)
            if key == "tight" and name == "sxor3":
                self.assertEqual(preview, (HERE/"sxor3.svg").read_text())
            self.assertEqual(row["area_um2"], cell.width*HEIGHT/1e6)
            self.assertEqual(row["height_um"], HEIGHT/1000)
            self.assertEqual(row["width_um"], cell.width/1000)
            self.assertEqual(row["logical_fets"], len(placement.devices))
            self.assertEqual(row["drawn_fets"], sum(map(len, placement.rows.values())))
            self.assertEqual(row["shared_diffusions"], sum(
                p.share_left for line in placement.rows.values() for p in line))
            self.assertEqual(row["directions"], directions(placement))
            self.assertEqual(row["ports"], list(placement.ports))
            self.assertEqual(row["pin_centres_nm"], {k: list(p) for k,p in cell.pins.items()})
            self.assertEqual([row[k] for k in ("drc_errors", "access_drc_errors")], [0, 0])
            self.assertTrue(row["mos_graph_match"] and row["gds_roundtrip_match"])
            self.assertEqual(sum(layer == "v2" for layer, *_ in access(cell).rects), len(cell.pins))
            self.check_netlist(placement, netlist[name], row)
            views.append(macro(cell, directions(placement)))
        self.assertEqual((HERE/f"{key}.lef").read_text(), "VERSION 5.8 ;\n"+"".join(views)+"END LIBRARY\n")

    def test_libraries(self):
        with TemporaryDirectory() as folder:
            for key in EXAMPLES:
                with self.subTest(library=key):
                    self.check_library(key, Path(folder)/"source.spice")

    def test_flat_renamed_cell_and_width_override(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)/"example.spice"
            path.write_text((HERE/"aoi21.spice").read_text().replace("aoi21", "logic17"))
            placement, cell, _, _, paired = compile_cell(
                [path], "logic17", {"wn": ".9"}, pitch=480, paired=True)
            self.assertTrue(paired)
            self.assertEqual(cell.name, "logic17")
            self.assertCountEqual((d.width for d in placement.devices), [900]*3+[1800]*3)
            self.assertEqual(set(cell.pins), {"a", "b", "c", "y"})
            self.assertEqual(directions(placement), directions(placement, ["y"]))
            with self.assertRaisesRegex(ValueError, "Unknown output"):
                directions(placement, ["vss"])

    def test_custom_cli_output_and_width_override(self):
        source = HERE/"aoi21.spice"
        with patch("generate.generate") as compile_library:
            main(["--top", "AOI21", "--param", "WN=.90", "--pitch", "480", "--paired",
                  "--output", "Y", "--out", "example", str(source)])
            compile_library.assert_called_once_with(
                "custom_aoi21", source.read_text(), {"aoi21": {"wn": ".90"}},
                pitch=480, outputs=["y"], paired=True, out=Path("example"))

    def test_reject_changed_extraction(self):
        placement = place([SURF/"and.spice"], "inv")
        raw = """.subckt inv
X0 out in vss vss sky130_fd_pr__nfet_01v8 l=0.15 w=0.55 as=0 ad=0 ps=0 pd=0
X1 vdd in out vdd sky130_fd_pr__pfet_01v8 l=0.15 w=1.10 as=0 ad=0 ps=0 pd=0
.ends
"""
        checked_deck(placement, raw)
        for changed in (raw.replace("1.10", "1.11"), raw.replace("out in", "in out"),
                        raw.replace("out vdd", "out vss")):
            with self.assertRaises(ValueError):
                checked_deck(placement, changed)


if __name__ == "__main__":
    unittest.main()
