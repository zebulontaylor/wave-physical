"""Compare row connectivity with the independent schematic reader used for LVS."""

from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from draw import SURF
from place import phases, place
from compare import SCHEMATICS, combine_parallel, flatten, read


class PlacementTests(unittest.TestCase):
    def check_rows(self, cell, reference, pitch=920, complementary=False):
        fingers = []
        for kind, row in cell.rows.items():
            previous = None
            for p in row:
                dev = p.device
                self.assertEqual(kind, dev.kind)
                self.assertEqual({p.left, p.right}, {dev.d, dev.s})
                self.assertEqual(p.share_left, previous is not None and previous.right == p.left)
                if previous:
                    gap = 1840 if pitch == 920 else 1150
                    step = pitch if dev.width == previous.device.width else max(pitch, 690)
                    self.assertEqual(p.x - previous.x, step if p.share_left else gap)
                self.assertEqual(dev.width % 5, 0)
                limits = {"n": 1200, "p": 2400} if complementary else {"n": 1500, "p": 2000}
                self.assertTrue(420 <= dev.width <= limits[kind])
                nets = tuple("0" if n == "vss" else n for n in (p.left, dev.g, p.right, dev.b))
                fingers.append((f"sky130_fd_pr__{kind}fet_01v8", Decimal("0.15"),
                                Decimal(dev.width) / 1000, nets))
                previous = p
        self.assertCountEqual(combine_parallel(reference), combine_parallel(fingers))

    def test_original_schematics(self):
        source = read("\n".join(path.read_text() for path in SCHEMATICS))
        for name in ("surf", "sbuf", "sand", "sxor", "smaj", "sxor3", "surf_rx", "surf_tx4"):
            with self.subTest(name=name):
                cell = place(SCHEMATICS, name)
                devices = list(flatten(source, name))
                self.assertEqual(cell.ports, tuple(source[name][0]))
                self.assertEqual(len(cell.devices), len(devices))
                self.check_rows(cell, devices)

    def test_gate_alignment_and_variants(self):
        paths = [SURF/"and.spice", SURF/"io/io.spice"]
        cell = place(paths, "io_nand", pitch=690)
        gates = [[(p.x, p.device.g) for p in row] for row in cell.rows.values()]
        self.assertEqual(gates[0], gates[1])
        self.assertEqual([x for x, gate in gates[0]], [1150, 1840])
        self.assertEqual(cell, place(paths, "IO_NAND", pitch=690))
        self.assertNotEqual(cell.rows, place(paths, "io_nand", pitch=690, variant=1).rows)

    def test_nested_width_override_and_unequal_fingers(self):
        args = {"wn": Decimal("2.405")}
        source = read("\n".join(path.read_text() for path in SCHEMATICS))
        cell = place(SCHEMATICS, "surf_tap", args, pitch=690)
        self.assertCountEqual([d.width for d in cell.devices if d.g == "g"], [2405, 4810])
        sizes = [p.device.width for row in cell.rows.values() for p in row if p.device.g == "g"]
        self.assertCountEqual(sizes, [1200, 1205, 1600, 1605, 1605])
        self.check_rows(cell, flatten(source, "surf_tap", args), pitch=690)

    def test_paired_columns_follow_widths_and_connectivity(self):
        source = read("\n".join(path.read_text() for path in SCHEMATICS))
        for name, params in (("inv", {"wn": "2.405"}), ("io_nand", {"wn": "1.15", "wp": "2.3"})):
            with self.subTest(name=name):
                args = {k: Decimal(v) for k, v in params.items()}
                cell = place(SCHEMATICS, name, args, pitch=480, complementary=True)
                for n, p in zip(cell.rows["n"], cell.rows["p"], strict=True):
                    self.assertEqual((n.x, n.device.g, 2 * n.device.width),
                                     (p.x, p.device.g, p.device.width))
                self.check_rows(cell, flatten(source, name, args), pitch=480, complementary=True)
        with self.assertRaisesRegex(ValueError, "twice as wide"):
            place(SCHEMATICS, "io_nand", complementary=True)

    def fixture(self, body, **options):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"fixture.spice"
            path.write_text(".subckt custom a b y vdd\n" + body + "\n.ends custom\n")
            return place([SURF/"and.spice", path], "custom", **options)

    def test_tight_pitch_changes_only_equal_width_spacing(self):
        for pitch in (480, 510):
            cell = self.fixture("""X1 y a n1 ndev w=1.5
X2 n1 a n2 ndev w=1.5
X3 n2 b 0 ndev w=1""", pitch=pitch)
            offsets = []
            for shifted in phases(cell, pitch):
                x, y, z = shifted.rows["n"]
                self.assertCountEqual((y.x - x.x, z.x - y.x), [pitch, 690])
                offsets.append(x.x - 1150)
            self.assertEqual(offsets, list(range(0, 460, 10)))

    def test_disconnected_cycles_and_odd_ends(self):
        # The four odd vertices of the star need two strips. A separate
        # all-even component containing two parallel edges needs one more.
        cell = self.fixture("""X1 y a n1 ndev
X2 y a n2 ndev
X3 y a n3 ndev
X4 m b 0 ndev
X5 m b 0 ndev""")
        self.assertEqual(len(cell.rows["n"]), 5)
        self.assertEqual(sum(not p.share_left for p in cell.rows["n"]), 3)
        self.assertEqual(cell.rows["p"], [])

    def test_reject_unsupported_or_ambiguous_graphs(self):
        for prompt, error in (
            ("X1 a y vdd missing", "Unknown subcircuit"),
            ("X1 a b y vdd custom", "Recursive"),
            ("X1 a b inv", "expects 3 ports"),
            ("X1 a y vdd inv size=1", "Unknown parameters"),
            ("X1 a y vdd inv wn={missing}", "Unknown parameter"),
            ("X1 a y vdd inv wn=0.419", "width"),
            ("X1 a y vdd inv wn=0.422", "width"),
            ("X1 a y vdd inv wn=1000", "two-tap span"),
            ("X1 a y vdd inv\nX1 b y vdd inv", "Duplicate instance"),
            ("X1 a b a y vdd surf\nX2 x1_mid a 0 ndev", "Ambiguous flattened net"),
            ("X1 y a 0 vdd sky130_fd_pr__nfet_01v8 l=0.15 w=1", "bulk"),
            ("X1 y a 0 0 sky130_fd_pr__nfet_01v8 l=0.18 w=1", "length"),
            ("X1 y a 0 0 sky130_fd_pr__nfet_01v8 l=0.15 w=1 m=2", "MOS parameters"),
            ("X1 y a 0 0 sky130_fd_pr__nfet_01v8_lvt l=0.15 w=1", "unsupported model"),
            ("X1 a y vdd inv\nCwire y 0 1f", "Unsupported SPICE"),
        ):
            with self.subTest(prompt=prompt), self.assertRaisesRegex(ValueError, error):
                self.fixture(prompt)


if __name__ == "__main__":
    unittest.main()
