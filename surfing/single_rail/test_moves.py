"""Check local edits before promoting a single-rail dot for routing."""

import json
import os
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
import unittest

from surfing.single_rail import balance, map as mapper, moves, pulse_schedule, retime, sizes


class MovesTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.parent = self.root / "parent"
        self.parent.mkdir()
        self.liberty = self.root / mapper.TT
        # Only the area reader needs Liberty for an unproved proposal.
        kinds = mapper.LOGIC | mapper.DELAYS | mapper.REWRITTEN_LOGIC | sizes.BASE.keys()
        self.liberty.write_text("library (test) {\n" + "".join(
            f'    cell ("{mapper.PREFIX}{kind}") {{\n        area : 10.0096;\n    }}\n'
            for kind in sorted(kinds)) + "}\n")
        cells = [
            dict(name="g1", stage=0, type="xor2_1", pins=dict(A="a", B="b", X="n1")),
            dict(name="g2", stage=0, type="xor2_1", pins=dict(A="n1", B="c", X="n2")),
            dict(name="g3", stage=0, type="a22oi_1", pins=dict(A1="a", A2="b", B1="n1", B2="c", Y="n3")),
            dict(name="l0_2", stage=0, type=mapper.RELAY, pins=dict(D="n2", E="e", FAST="f", X="sum0")),
            dict(name="l0_3", stage=0, type=mapper.RELAY, pins=dict(D="n3", E="e", FAST="f", X="sum1")),
        ]
        self.design = dict(inputs=["a", "b", "c"], outputs=["sum0", "sum1"], phases=["f"],
                           evaluates=["e"], cells=cells, banks=[dict(depth=2, relays=2)], depth_limit=2)
        edits = [dict(sink="g2/B", cell=mapper.PREFIX + moves.SHORT, count=1)]
        balance.insert(self.design, edits)
        mapper.emit(self.parent, self.design)
        self.design["sha256"] = {p.name: retime.digest(p)
                                 for p in (self.liberty, mapper.RTL, self.parent / "mapped.v")}
        report = dict(mapped_sha256=self.design["sha256"]["mapped.v"], edits=edits)
        (self.parent / "design.json").write_text(json.dumps(self.design))
        (self.parent / "balance.json").write_text(json.dumps(report))
        self.schedule = dict(stages=[dict(relays=[
            dict(name="l0_2", slack_ps=dict(setup=4, hold=99)),
            dict(name="l0_3", slack_ps=dict(setup=20, hold=1)),
        ])])

    def test_proposals(self):
        proposals = moves.propose(self.parent, self.schedule, self.liberty, limit=5)
        self.assertEqual({move["kind"] for move in proposals},
                         {"swap", "size", "pad", "duplicate", "rewrite"})
        self.assertEqual(proposals, moves.propose(self.parent, self.schedule, self.liberty, limit=8)[:5])
        for move in proposals:
            with self.subTest(move=move):
                out = self.root / move["kind"]
                report = moves.apply(self.parent, out, self.liberty, move, prove=False)
                child, _ = moves._load(out, self.liberty)
                self.assertEqual(report["mapped_sha256"], child["sha256"]["mapped.v"])
                self.assertNotIn("stages", report)
                for word in range(8):
                    self.assertEqual(mapper.evaluate(child, word), mapper.evaluate(self.design, word))

    def test_mixed_chain_and_swap(self):
        move = dict(kind="batch", moves=[
            dict(kind="swap", target="g2", pins=["A", "B"]),
            dict(kind="pad", target="g2/B", chain=[moves.LONG, moves.SHORT]),
        ])
        out = self.root / "mixed"
        report = moves.apply(self.parent, out, self.liberty, move, prove=False)
        self.assertEqual(report["delay_area_um2"], 20.0192)
        child, _ = moves._load(out, self.liberty)
        pads = [c for c in child["cells"] if c["type"] in mapper.DELAYS]
        self.assertEqual([c["type"] for c in pads], [moves.LONG, moves.SHORT])
        self.assertEqual(pads[0]["pins"]["A"], "n1")
        self.assertEqual(pads[1]["pins"]["A"], pads[0]["pins"]["X"])
        self.assertEqual(moves._unpad(child, report), {"g2/B": [moves.LONG, moves.SHORT]})
        self.assertEqual(self.design, json.loads((self.parent / "design.json").read_text()))

    def test_reject_stale_inputs(self):
        with self.assertRaisesRegex(ValueError, "stale schedule"):
            moves.propose(self.parent, dict(self.schedule, mapped_sha256="other"), self.liberty)
        self.schedule["stages"][0]["relays"].pop()
        with self.assertRaisesRegex(ValueError, "disagree on relays"):
            moves.propose(self.parent, self.schedule, self.liberty)
        for move in (dict(kind="swap", target="g3", pins=["A1", "B1"]),
                     dict(kind="pad", target="l0_2/E", chain=[moves.SHORT]),
                     dict(kind="size", target="g2", cell="nand2_2"),
                     dict(kind="duplicate", target="g2", sink="l0_2/D")):
            with self.subTest(move=move), self.assertRaises(ValueError):
                moves.apply(self.parent, self.root / "invalid", self.liberty, move, prove=False)
        path = self.parent / "balance.json"
        report = json.loads(path.read_text())
        report["edits"][0]["sink"] = "g2/A"
        path.write_text(json.dumps(report))
        with self.assertRaisesRegex(ValueError, "delay chains"):
            moves.prove(self.parent, self.liberty)
        (self.parent / "mapped.v").write_text("stale")
        with self.assertRaisesRegex(ValueError, "hash mismatch"):
            moves.prove(self.parent, self.liberty)

    def test_keep_pad_sinks_after_rewrite(self):
        out = self.root / "padded"
        move = dict(kind="pad", target="g3/A1", chain=[moves.LONG])
        moves.apply(self.parent, out, self.liberty, move, prove=False)
        proposals = moves.propose(out, self.schedule, self.liberty, limit=100)
        rewrites = [move["option"] for move in proposals if move["kind"] == "rewrite"]
        self.assertEqual(rewrites, ["split"])
        child = self.root / "split"
        move = dict(kind="rewrite", target="g3", option="split")
        moves.apply(out, child, self.liberty, move, prove=False)
        design, report = moves._load(child, self.liberty)
        self.assertEqual(moves._unpad(design, report)["g3/A1"], [moves.LONG])

    @unittest.skipUnless(os.getenv("SKY130HD"), "set SKY130HD to the test library directory")
    def test_p24(self):
        liberty = Path(os.environ["SKY130HD"]) / mapper.TT
        archive = Path(__file__).with_name("evidence") / "carry5.tar.xz"
        with tarfile.open(archive) as tar:
            for name in ("mapped.v", "design.json", "balance.json", "source.v"):
                (self.parent / name).write_bytes(tar.extractfile(name).read())
        bounds = pulse_schedule.estimate(self.parent / "design.json", liberty)
        schedule = pulse_schedule.choose(bounds, eval_width_ps=155, advance_ps=110, calibrated=True)
        move = moves.propose(self.parent, schedule, liberty, limit=1)[0]
        out = self.root / "p24"
        report = moves.apply(self.parent, out, liberty, move, prove=False)
        self.assertFalse((out / "cec.log").exists())
        checked = moves.prove(out, liberty)
        self.assertIn("Networks are equivalent", (out / "cec.log").read_text())
        self.assertEqual(checked["mapped_sha256"], report["mapped_sha256"])
        self.assertEqual(len(checked["stages"]), 2)
        self.assertEqual(checked["delay_area_um2"], 140.1344)
        self.assertEqual(checked["area_um2"], 2294.7008)


if __name__ == "__main__":
    unittest.main()
