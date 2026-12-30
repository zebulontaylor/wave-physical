"""Exercise HD placement and its DEF audit without OpenROAD or a PDK."""

from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.registered_route import place, run, tile


def hd_graph(is_tile=False, split=False, spares=False):
    cells, _ = run.boundary(is_tile, split, spares)
    return dict(profile="tight", cells=cells, spares=spares,
                physical_kinds={k: v[0] for k, v in cells.items()},
                widths=dict(dlxtn_1=12, clkinv_2=4, bufinv_16=24, dfxtp_1=16,
                            clkbuf_4=6, clkinv_4=7))


class PlacementTests(unittest.TestCase):
    def test_ordered_pack_legalizes_colliding_targets(self):
        targets = [(4, 7), (4, 8)]
        starts = place.pack(16, targets)
        feasible = [(a, b) for a in range(13) for b in range(13)
                    if b >= a+6 and a != 1 and b != 11]
        def cost(pair):
            return sum((x+2-t)**2 for x, (_, t) in zip(pair, targets))
        self.assertEqual(tuple(starts), min(feasible, key=cost))
        with self.assertRaisesRegex(ValueError, "insufficient sites"):
            place.pack(9, targets)

    def test_rejects_overlap_single_site_gap_and_repeat(self):
        graph = dict(widths={"cell": 2}, physical_kinds={"a": "cell", "b": "cell"})
        for x in (0, 1, 3):
            strip = place.Strip(graph, 0, 0, 8, 2)
            strip.put("a", 0, 1)
            with self.assertRaises(ValueError):
                strip.put("a", 2, 0)
            strip.put("b", x, 1)
            with self.assertRaises(ValueError):
                strip.check()

    def test_all_launch_clocks_and_capture_leaves_face_their_loads(self):
        graph = hd_graph()
        cells = graph["cells"]
        # Coincident targets force both strips to legalize the clusters.
        core = SimpleNamespace(pin=lambda key: (88000, 95000),
                               graph={"nets":{"clk":["clk", "xb0_0:a"]}})
        low = place.Strip(graph, 10120, 10880, 342, place.BOTTOM)
        high = place.Strip(graph, 10120, 179520, 342, place.TOP)
        place.launch(low, core)
        place.capture(high, core, 204960)
        low.check()
        high.check()
        self.assertEqual(low.cells.keys() | high.cells.keys(), cells.keys())
        for i in range(32):
            name = f"xl{i}"
            x, _, orient = low.cells[name]
            bank = "x"+cells[name][1]["GATE_N"]
            gate = x+(low.width(name)*place.DX if orient in ("FN", "S") else 0)
            self.assertEqual(gate, low.cells[bank][0]+low.width(bank)*place.DX//2)
        for i in range(10):
            name = f"xout{i}"
            x, _, orient = high.cells[name]
            leaf = "x"+cells[name][1]["CLK"]
            clock = x+(high.width(name)*place.DX if orient == "FN" else 0)
            self.assertLessEqual(abs(clock-high.cells[leaf][0]), high.width(leaf)*place.DX)
        for strip, n in ((low, 32), (high, 11)):
            self.assertEqual(len({p[1] for p in strip.ports.values()}), n)
            for _, a, _, c, _ in strip.ports.values():
                self.assertEqual((a+c)//2 % place.DX, 230)

    def test_assignment_accounts_for_both_driver_arms(self):
        pair = [(0, 10), (100, 10)]
        self.assertLess(place.drive_cost((50, 0), pair), place.drive_cost((0, 0), pair))
        # Picking the nearest free slot for item 0 forces a costly second match.
        costs = {(0, 0): 1, (0, 1): 2, (1, 0): 3, (1, 1): 10}
        self.assertEqual(place.match([0, 1], [0, 1], costs), (1, 0))

    def test_mirrored_tile_places_four_banks_and_all_shared_inputs(self):
        graph = hd_graph(True)
        graph["nets"] = {f"d{i}": {"a": "input", "b": "input"} for i in range(64)}
        graph["nets"].update({f"spine{i}": {"a": "input"} for i in range(4)})
        core = SimpleNamespace(pin=lambda key: (40000, 80000) if key == "a" else (210000, 290000))
        low, mid, high = [place.Strip(graph, 10120, 0, 721, n)
                          for n in (tile.END, tile.MIDDLE, tile.END)]
        mirror = 172960
        tile.launch(mid, core)
        tile.receivers(low, core, mirror, True)
        tile.receivers(high, core, mirror, False)
        for strip in (low, mid, high):
            strip.check()
        self.assertEqual(low.cells.keys() | mid.cells.keys() | high.cells.keys(),
                         graph["cells"].keys())
        self.assertEqual(len(set(mid.ports.values())), 64)
        self.assertEqual(len(low.ports), 20)
        self.assertEqual(len(high.ports), 20)
        for i in range(20):
            x, y, _ = high.cells[f"xout{i}"]
            xb, yb, _ = low.cells[f"xout{i+20}"]
            self.assertEqual((xb, yb), (x, (tile.END-1)*place.DY-y))

    def test_folded_groups_fit_six_rows_with_whole_data_chains(self):
        for is_tile, n, sites in ((False, 32, 291), (True, 64, 578)):
            graph = hd_graph(is_tile)
            graph["profile"] = "folded"
            pair = {"a": "input", "b": "input"} if is_tile else {"a": "input"}
            graph["nets"] = {f"d{i}": pair for i in range(n)}
            core = SimpleNamespace(pin=lambda key: (20000, 40000) if key == "a" else (250000, 40000))
            strip = place.Strip(graph, 10120, 10880, sites, 6)
            place.folded_launch(strip, core, tile=is_tile)
            strip.check()
            self.assertEqual(len(strip.cells), 212 if is_tile else 103)
            self.assertEqual(len(set(strip.ports.values())), n)
            for i in range(n):
                latch, driver = f"xl{i}", f"xboost{i}"
                inv = f"xinv{i}" if is_tile else f"xdb{i}"
                chain = (inv, latch, driver) if is_tile else (latch, inv, driver)
                for first, second in zip(chain, chain[1:]):
                    x, y, orientation = strip.cells[first]
                    step = -strip.width(second) if orientation in ("S", "FN") else strip.width(first)
                    self.assertEqual(strip.cells[second], (x+step*place.DX, y, orientation))
            with self.assertRaisesRegex(ValueError, "insufficient sites"):
                place.folded_launch(place.Strip(graph, 10120, 10880, sites-60, 6), core, tile=is_tile)

    def test_folded_tile_split_roots_follow_their_inverters(self):
        graph = hd_graph(True, split=True)
        graph["profile"] = "folded"
        mirror = 143060
        def pin(key):
            bit = int(key.split(":")[0][3:])
            x = 36000+bit%10*10000
            return (2*mirror-x if bit//10 % 2 else x), 30000
        for lower in (False, True):
            strip = place.Strip(graph, 10120, 0, 578, tile.END)
            tile.receivers(strip, SimpleNamespace(pin=pin), mirror, lower)
            strip.check()
            self.assertEqual(len(strip.cells), 58)
            for col in (0, 1):
                prefix = f"xk{2*lower+col}_"
                for i, root in enumerate(("caproot0", "caproot3")):
                    leaf = prefix+f"cap0_{i}b"
                    self.assertEqual("x"+graph["cells"][leaf][1]["A"], prefix+root)
                    x, y, _ = strip.cells[leaf]
                    a, b, _ = strip.cells[prefix+root]
                    self.assertEqual(y, b)
                    self.assertLessEqual(abs(x-a), 14*place.DX)

    def test_clock_loads_abut_each_leaf_and_leave_launch_tap_sites(self):
        graph = hd_graph(True, split=True, spares=True)
        graph["profile"] = "folded"
        graph["nets"] = {f"d{i}": {"a": "input", "b": "input"} for i in range(64)}
        core = SimpleNamespace(pin=lambda key: (70000, 64000))
        middle = place.Strip(graph, 10120, 152320, 578, tile.MIDDLE)
        place.folded_launch(middle, core, tile=True)
        middle.check()
        for row in middle.rows:
            start = last = 0
            for left, right in sorted(row):
                if left != last:
                    self.assertGreaterEqual(left-last, 2)
                    start = left
                self.assertLessEqual(right-start, 49)
                last = right
            self.assertGreaterEqual(middle.sites-last, 2)
        placed = set(middle.cells)
        for lower in (False, True):
            strip = place.Strip(graph, 10120, 0, 578, tile.END)
            tile.receivers(strip, core, 143060, lower)
            strip.check()
            placed.update(strip.cells)
            for col in (0, 1):
                prefix = f"xk{2*lower+col}_"
                for index in range(6):
                    load = prefix+f"load{index}"
                    leaf = prefix+f"cap{index//2}_{index%2}"
                    x, y, _ = strip.cells[load]
                    a, b, _ = strip.cells[leaf]
                    self.assertEqual(y, b)
                    if col:
                        self.assertEqual(a+strip.width(leaf)*place.DX, x)
                    else:
                        self.assertEqual(x+strip.width(load)*place.DX, a)
        self.assertEqual(placed, graph["cells"].keys())
        self.assertEqual(len(placed), 352)

    def test_def_checks_master_site_flip_and_port_box(self):
        graph = dict(physical_kinds={"xl0": "latch"}, ports={"ext0": "input"})
        layout = SimpleNamespace(rows=[("10120", "10880", "N", "10", "460")],
                                 instances={"xl0": (10580, 10880, "FN")},
                                 ports={"ext0": ("met2", 10280, 0, 10420, 485)})
        text = """UNITS DISTANCE MICRONS 1000 ;
DIEAREA ( 0 0 ) ( 24000 24000 ) ;
ROW ROW_0 unithd 10120 10880 N DO 10 BY 1 STEP 460 0 ;
COMPONENTS 1 ;
    - xl0 latch + FIXED ( 10580 10880 ) FN ;
END COMPONENTS
PINS 1 ;
    - ext0 + NET ext0 + DIRECTION INPUT + USE SIGNAL
      + PORT
        + LAYER met2 ( -70 -242 ) ( 70 243 )
        + PLACED ( 10350 242 ) N ;
END PINS
"""
        def audit(payload):
            return place.check_def(payload, graph, layout, [("unithd", 1)], (24000, 24000))
        self.assertAlmostEqual(audit(text)["placed_core_area_um2"], 12.512)
        for a, b in [("latch", "other"), ("FIXED", "PLACED"), ("FN", "N"),
                     ("10580", "11040"), ("unithd", "unithddbl"), ("10350", "10810"),
                     ("INPUT", "OUTPUT"), ("243", "242"), ("met2", "met3")]:
            with self.subTest(change=a), self.assertRaises(ValueError):
                audit(text.replace(a, b))


if __name__ == "__main__":
    unittest.main()
