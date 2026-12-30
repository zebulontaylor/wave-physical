"""Exercise congestion accounting and guide round trips without OpenROAD."""

import json
from pathlib import Path
import tempfile
import unittest

from surfing.compact_repairs import guides


def grid(limit=3):
    return {(x,y,z):limit for x in range(8) for y in range(6) for z in range(2,6)}


class Trees(unittest.TestCase):

    def test_leaf_connects_four_corners_with_no_blocked_trunk(self):
        pins = {(1, 1, 2), (5, 1, 2), (1, 4, 2), (5, 4, 2)}
        free = grid(0)
        for x in range(1, 5):
            free[x, 1, 3] = 1
        for y in range(1, 4):
            free[1, y, 2] = free[5, y, 4] = 1
        trees = list(guides.leaf_trees(pins, (1, 1, 2), free, set()))
        self.assertTrue(trees)
        for vertices, edges in trees:
            self.assertTrue(pins <= vertices)
            self.assertEqual(edges, {k for k in free if free[k]})
        free[1, 3, 2] = 0
        self.assertFalse(list(guides.leaf_trees(pins, (1, 1, 2), free, set())))

    def test_route_preserves_all_terminals_via_stacks_and_capacity(self):
        pins = {(1, 1, 2), (5, 1, 2), (3, 4, 2)}
        free = grid(0)
        for x in range(1,5):
            free[x,1,3] = 1
        for y in range(1,4):
            free[3,y,4] = 1
        points, edges = guides.tree(pins, free, set())
        self.assertTrue(pins <= points)
        self.assertEqual(edges, {k for k in free if free[k]})
        self.assertIn((3,4,3), points)
        self.assertEqual(guides.expand(guides.strips(points,edges,100),100), (points,edges))

    def test_blockage_forces_a_layer_change(self):
        pins = {(1, 2, 2), (4, 2, 2)}
        free = grid(0)
        for x in range(1,4):
            free[x,2,5] = 1
        points, edges = guides.tree(pins, free, set())
        self.assertTrue(all(z == 5 for x,y,z in edges))
        self.assertTrue({(x,2,z) for z in (3,4) for x in (1,4)} <= points)
        free[2,2,5] = 0
        self.assertIsNone(guides.tree(pins, free, set()))
        self.assertIsNotNone(guides.tree(pins, free, {(2,2,5)}))

    def test_bad_capacity_or_direction_rejected(self):
        with self.assertRaisesRegex(ValueError, "incomplete"):
            guides.capacity("0 100\n0 100\n0 0 2 2 1")
        with self.assertRaisesRegex(ValueError, "bad grid"):
            guides.capacity("0 100\n0 100\n0 0 2 2 1\n0 0 2 2 1")
        with self.assertRaisesRegex(ValueError, "wrong-way"):
            guides.expand([(0,0,200,100,2)],100)

    def test_only_the_outer_grid_tile_can_be_wider(self):
        boxes = [(100, 100, 450, 200, 3)]
        points, edges = guides.expand(boxes, 100, (450, 300))
        self.assertEqual(points, {(1,1,3), (2,1,3), (3,1,3)})
        self.assertEqual(edges, {(1,1,3), (2,1,3)})
        with self.assertRaisesRegex(ValueError, "on grid"):
            guides.expand(boxes, 100, (500,300))
        with self.assertRaisesRegex(ValueError, "exceeds die"):
            guides.expand(boxes, 100, (400,300))


class Trial(unittest.TestCase):

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.path = root = Path(work.name)
        cells = {"a":["buf",{}], "b":["buf",{}]}
        graph = {"cells":cells, "ports":{}, "nets":{"n1":{"a:y":"output","b:a":"input"},
                                                     "clk":{"a:a":"input","b:y":"output"}}}
        (root/"graph.json").write_text(json.dumps(graph))
        (root/"cells.lef").write_text("""MACRO buf
  ORIGIN 0 0 ;
  SIZE 1.000 BY 1.000 ;
  PIN a
    PORT
      LAYER met2 ;
      RECT 0.400 0.400 0.600 0.600 ;
    END
  END a
  PIN y
    PORT
      LAYER met2 ;
      RECT 0.700 0.400 0.900 0.600 ;
    END
  END y
END buf
""")
        (root/"placed.def").write_text("""UNITS DISTANCE MICRONS 1000 ;
 - a buf + PLACED ( 1000 0 ) N ;
 - b buf + PLACED ( 4000 0 ) FN ;
""")
        usage = "".join(f"{x} {y} {z} {n}.0 0.0\n" for (x,y,z),n in grid().items())
        (root/"capacity.tsv").write_text(
            "0 1000 2000 3000 4000 5000 6000 7000\n0 1000 2000 3000 4000 5000\n"+usage)
        # The data net and clock share the same 13-edge detour.
        detour = [(1000,0,2000,6000,2), (1000,5000,5000,6000,3), (4000,0,5000,6000,2)]
        text = guides.serialize({"n1":detour, "clk":detour})
        (root/"route.guide").write_text(text)

    def test_only_long_data_guides_change(self):
        info = guides.run(self.path)
        self.assertEqual(info["changed"], ["n1"])
        self.assertEqual(info["candidates"]["n1"]["repaired_steps"], 3)
        imported = self.path/"imported.guide"
        ordered = guides.parse((self.path/"repaired.guide").read_text())
        imported.write_text(guides.serialize({k:v[::-1] for k,v in ordered.items()}))
        self.assertEqual(guides.run(self.path, verify=True), info)
        imported.write_text((self.path/"route.guide").read_text())
        with self.assertRaisesRegex(ValueError, "guide import"):
            guides.run(self.path, verify=True)

    def test_missing_net_rejected(self):
        path = self.path/"route.guide"
        path.write_text(path.read_text().split("clk")[0])
        with self.assertRaisesRegex(ValueError, "inventory"):
            guides.run(self.path)

    def test_mixed_height_keeps_hd_access_untouched(self):
        path = self.path/"graph.json"
        g = json.loads(path.read_text())
        hd = "sky130_fd_sc_hd__dfxtp_1"
        g.update(design="tile_reg", physical_kinds={"a":"buf", "b":"buf", "c":hd})
        g["cells"]["c"] = [hd, {}]
        path.write_text(json.dumps(g))
        with (self.path/"cells.lef").open("a") as f:
            f.write(f"MACRO {hd}\n  ORIGIN  0.000000  0.000000 ;\nEND {hd}\n")
        with (self.path/"placed.def").open("a") as f:
            f.write(f" - c {hd} + FIXED ( 6000 0 ) N ;\n")
        self.assertEqual(guides.run(self.path)["changed"], ["n1"])
        g["nets"]["n1"]["c:D"] = "input"
        path.write_text(json.dumps(g))
        with self.assertRaisesRegex(ValueError, "non-core"):
            guides.run(self.path)

    def test_mirrored_leaf_access_cells(self):
        layout = guides.placement(self.path)
        macros = {"buf": (self.path/"cells.lef").read_text()}
        tiles = {(i, j, 2) for i in range(40,50) for j in range(10)}
        # b is mirrored. Its y port at 0.7..0.9 maps to 4.1..4.3 micrometres.
        self.assertEqual(guides.access_cells(layout, "b:y", tiles, 100, macros),
                         {(x, y, 2) for x in (41,42) for y in (4,5)})

    def test_leaf_screen_requires_capacitance_improvement(self):
        layout = guides.placement(self.path)
        macros = {"buf": (self.path/"cells.lef").read_text()}
        old = guides.parse((self.path/"route.guide").read_text())["n1"]
        model = {"profile_ff": [1]*8, "resistance_ohm": [1]*7}
        revised, info = guides.repair_leaf(layout, "n1", old, 1000, grid(), macros, model)
        self.assertLess(info["repaired_estimate_ff"], info["original_estimate_ff"])
        self.assertLess(info["repaired_estimate_ohm"], info["original_estimate_ohm"])
        self.assertNotEqual(revised, old)
        # A span-only model cannot distinguish the two candidates.
        model["profile_ff"][-2:] = [0, 0]
        revised, info = guides.repair_leaf(layout, "n1", old, 1000, grid(), macros, model)
        self.assertIn("kept", info)
        self.assertEqual(revised, old)

    def test_registered_lower_layer_guides_are_kept(self):
        path = self.path/"route.guide"
        nets = guides.parse(path.read_text())
        nets["n1"].append((1000,0,2000,1000,1))
        path.write_text(guides.serialize(nets))
        self.assertEqual(guides.run(self.path)["changed"], [])

    def test_edge_branch_preserves_access_and_uses_interior_tracks(self):
        graph = self.path/"graph.json"
        g = json.loads(graph.read_text())
        branch = "p0_1_b1"
        g["nets"][branch] = g["nets"].pop("n1")
        graph.write_text(json.dumps(g))
        placement = self.path/"placed.def"
        placement.write_text(placement.read_text().replace(" 0 )", " 1000 )")+
                             "DIEAREA ( 0 0 ) ( 8100 13300 ) ;\n")
        grid_rows = [" ".join(str(i*1000) for i in range(n)) for n in (8,13)]
        grid_rows.extend(f"{x} {y} {z} 1 0" for x in range(8) for y in range(13) for z in range(2,6))
        (self.path/"capacity.tsv").write_text("\n".join(grid_rows)+"\n")
        detour = [(1000,1000,2000,13300,2), (1000,12000,5000,13300,3), (4000,1000,5000,13300,2)]
        (self.path/"route.guide").write_text(guides.serialize({branch:detour, "clk":detour}))
        (self.path/"leaf_guides").touch()
        self.assertEqual(guides.run(self.path)["changed"], [])
        threshold = self.path/"edge_detours"
        threshold.write_text("16\n")
        info = guides.run(self.path)
        self.assertEqual(info["changed"], [branch])
        self.assertEqual(info["candidates"][branch]["original_steps"], 25)
        self.assertEqual(info["candidates"][branch]["repaired_steps"], 3)
        (self.path/"imported.guide").write_bytes((self.path/"repaired.guide").read_bytes())
        self.assertEqual(guides.run(self.path, verify=True), info)
        threshold.write_text("23\n")
        self.assertEqual(guides.run(self.path)["changed"], [])

    def test_no_spare_capacity_keeps_original_guides(self):
        path = self.path/"capacity.tsv"
        path.write_text(path.read_text().replace("3.0 0.0","3.0 3.0"))
        self.assertEqual(guides.run(self.path)["changed"], [])
        self.assertEqual((self.path/"route.guide").read_text(),
                         (self.path/"repaired.guide").read_text())


if __name__ == "__main__":
    unittest.main()
