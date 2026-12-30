"""Offline DEF geometry and archived physical evidence checks."""

from collections import Counter
from hashlib import sha256
import json
from math import hypot
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
import unittest
import xml.etree.ElementTree as ET

from geometry import (HERE, cut_array, masters, nm, parse, patch_metal, paths,
                      route_box, row_contacts, technology, supply_rows)
from corners import corners
from run import digest, hole_diagnostic
from export import bind
from square import candidates, legal
from compiled import check_source, profile
from placed import conductors


class GeometryTest(unittest.TestCase):
    def test_placement_requires_independent_signal_pins(self):
        ports = dict(pin_count=3,islands=3,route_shapes=0)
        power = dict(pin_count=2,islands=1,route_shapes=100)
        data = dict(shorts=[],missing=[],terminals=7,distinct_conductors=5,probes=207,
                    signals=dict(VDD=power,VSS=power,a=ports))
        self.assertEqual(conductors(data,7,2)["isolated_signal_terminals"],3)
        for key,value in (("VDD",power|{"islands":2}),("a",ports|{"islands":1}),
                          ("a",ports|{"route_shapes":1})):
            with self.assertRaises(ValueError):
                conductors(data|{"signals":data["signals"]|{key:value}},7,2)

    def test_compiled_profiles(self):
        spec = dict(topology="compiled",profile="tight",control_profile="narrow",
                    design="test",padfree=True,physical_kinds={"x1":"sand"},counts={"sand":1})
        self.assertEqual(profile(spec),"tight")
        self.assertEqual(profile(spec|{"profile":"folded"}),"folded")
        self.assertEqual(profile(spec|{"profile":"weak"}),"weak")
        self.assertEqual(profile(spec|{"profile":"stagger"}),"stagger")
        mixed = spec|{"topology":"compiled_registered"}
        with self.assertRaisesRegex(ValueError,"--registered"):
            profile(mixed)
        self.assertEqual(profile(mixed,registered=True),"tight")
        for change in ({"control_profile":"unknown"},{"topology":"tile"},{"counts":{"sand":2}},
                       {"profile":"inset"},{"padfree":False},{"physical_kinds":{}}):
            with self.assertRaises(ValueError):
                profile(spec|change)

    def test_metal_rectangles(self):
        text = ("PINS 1 ;\n - a + NET a ;\nEND PINS\nNETS 1 ;\n"
                " - a ( PIN a ) + USE SIGNAL\n      + ROUTED met2 ( 500 400 ) ( * 850 ) ;\nEND NETS\n")
        edit = dict(net="a",anchor_nm=[500,400],rect_nm=[420,330,770,670])
        result = patch_metal(text,[edit])
        addition = "\n      NEW met2 ( 500 400 ) RECT ( -80 -70 270 270 )"
        self.assertIn("( * 850 )"+addition+" ;",result)
        self.assertEqual(result.replace(addition,""),text)
        with self.assertRaises(ValueError):
            patch_metal(text,[dict(edit,net="b")])

    def test_hole_diagnostic(self):
        checks = dict(magic_rules=["met2.7"],euclidean_rules=["met2.7"])
        rules = {"m2.7":1}
        self.assertTrue(hole_diagnostic(checks,rules))
        self.assertFalse(hole_diagnostic(checks,rules|{"m2.2":1}))
        self.assertFalse(hole_diagnostic(checks|{"magic_rules":["met2.7","met3.2"]},rules))
        self.assertFalse(hole_diagnostic(checks|{"euclidean_rules":[]},rules))

    def test_compiled_bindings(self):
        from surfing.wires.build import connectivity,macro_text
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            support = HERE.parent/"autocell/narrow.lef"
            logic = HERE.parent/"cell_shrink/folded.lef"
            deck = ("Xb0_neg0 clk b0_neg0 vdd inv wn=0.8\n"
                    "Xtx d0 clk a b vdd surf_tx\nXg1 a b b0_neg0 t1 n1 vdd sbuf\n"
                    "Xrx t1 n1 clear q0 vdd surf_rx\n")
            (folder/"source.spice").write_text(deck)
            kinds = dict(xb0_neg0="inv_055",xtx="surf_tx",xg1="sbuf",xrx="surf_rx")
            lef = "\n".join(macro_text((logic if k=="sbuf" else support).read_text(),k)
                            for k in kinds.values())
            (folder/"cells.lef").write_text(lef)
            graph = connectivity(deck)
            graph.update(design="mini",topology="compiled",profile="folded",control_profile="narrow",
                         ladder=[55],padfree=True,physical_kinds=kinds,counts=Counter(kinds.values()),
                         deck_sha256=digest(folder/"source.spice"),layout_sha256=digest(logic),
                         support_sha256=digest(support),dense_spice_sha256=digest(logic.with_suffix(".spice")),
                         narrow_spice_sha256=digest(support.with_suffix(".spice")))
            check_source(folder,graph)
            weak = HERE.parent/"boost_power/weak.lef"
            variant = graph|dict(profile="weak",layout_sha256=digest(weak),
                                dense_spice_sha256=digest(weak.with_suffix(".spice")))
            with self.assertRaisesRegex(ValueError,"LEF geometry"):
                check_source(folder,variant)
            (folder/"cells.lef").write_text(lef.replace(macro_text(logic.read_text(),"sbuf"),
                                                        macro_text(weak.read_text(),"sbuf")))
            check_source(folder,variant)
            (folder/"cells.lef").write_text(lef)
            with self.assertRaisesRegex(ValueError,"drive choices"):
                check_source(folder,graph|{"ladder":[80]})
            (folder/"cells.lef").write_text(lef.replace("CLASS CORE","CLASS BLOCK",1))
            with self.assertRaisesRegex(ValueError,"LEF geometry"):
                check_source(folder,graph)
            graph["cells"]["xg1"][1]["at"] = "b"
            with self.assertRaisesRegex(ValueError,"compiled cells"):
                check_source(folder,graph)

    def test_square_jog(self):
        route = """PINS 1 ;
- a + NET a ;
END PINS
NETS 2 ;
- a ( one Y ) ( two A )
  + ROUTED met3 ( 1000 1000 ) ( * 1590 )
  NEW met3 ( 1000 1000 ) ( 1230 * )
  NEW met3 ( 1230 925 ) ( * 1000 ) ;
- b ( three Y ) + ROUTED met3 ( 1920 1590 ) RECT ( -390 -150 0 150 ) ;
END NETS"""
        wires = [("met3",850,850,1150,1740),("met3",850,850,1380,1150),
                 ("met3",1080,775,1380,1150)]
        nets = {"a":([],wires),"b":([],[("met3",1530,1440,1920,1740)])}
        hits = corners(nets)
        good = [(k,old,new) for k,old,new in candidates(route,hits)
                if legal(nets,{},k[1],old,new)]
        self.assertEqual(len(good),1)
        key,old,new = good[0]
        self.assertEqual(key[-1],-10)
        self.assertEqual(sum(r.length for r in old),sum(r.length for r in new))
        branch = route.replace(" ;\n- b","\n  NEW met3 ( 1230 1000 ) ( 2190 * ) ;\n- b",1)
        self.assertFalse(list(candidates(branch,hits)))

    def test_export(self):
        cards = (".subckt top\nX1 a# n VSS VSS sky130_fd_pr__nfet_01v8 l=0.15 w=0.8\n"
                 "C1 a# VSS 0.81f\nC2 a# n 0.32p\nC3 n VSS -0\n.ends\n")
        mapping = {"a#":"hidden","n":"n","vss":"0"}
        module,flat,info = bind(cards,mapping,["q10","q2"],"top")
        self.assertEqual(info["ports"],["q2","q10","vdd","vss"])
        self.assertEqual(info["cards"],dict(mos=1,coupling=1,supply=1,zero_omitted=1))
        self.assertEqual(info["capacitance_ff"],dict(coupling=320,supply=.81))
        self.assertIn("Xlayout_1 hidden n vss vss ",module)
        self.assertIn("Mlayout_1 hidden n 0 0 sky130_fd_pr__nfet_01v8__model ",flat)
        self.assertIn("Clayout_1 hidden 0 0.81f",flat)
        with self.assertRaisesRegex(ValueError,"Unsupported card"):
            bind("R1 n VSS 1",mapping,[],"top")

    def test_row_polarity_and_occupancy(self):
        rows = ("ROW r0 unithddbl 460 0 N DO 10 BY 1 STEP 460 0 ;\n"
                "ROW r1 unithddbl 460 5440 FS DO 10 BY 1 STEP 460 0 ;\n")
        sizes = {"small":(1840,5440)}
        cells = {"one":("small",460,0,"FN"),"two":("small",920,5440,"S")}
        rails = supply_rows(rows,cells,sizes)
        self.assertEqual(rails,{("VSS",460,-240,5060,240),("VDD",460,5200,5060,5680),
                                ("VSS",460,10640,5060,11120)})
        for bad in (("small",460,0,"FS"),("small",925,0,"N"),("small",920,0,"N")):
            with self.assertRaises(ValueError):
                supply_rows(rows,cells|{"bad":bad},sizes)

    def test_segment_extensions(self):
        self.assertEqual(route_box("met2","10 110","* 10 0",140,70),("met2",-60,10,80,180))
        self.assertEqual(route_box("met3","500 400 0","700 *",300,150),("met3",500,250,850,550))
        self.assertEqual(route_box("met1","0 100","1000 100",480,0),("met1",0,-140,1000,340))
        with self.assertRaisesRegex(ValueError,"Diagonal"):
            route_box("met1","0 100","1000 300",480,0)
        with self.assertRaisesRegex(ValueError,"Off-grid"):
            nm("0.0001")

    def test_supply_via_outside_row(self):
        row = ("VSS",10120,10640,159620,11120)
        rail = ("met1",10120,10640,160190,11120)
        land = ("met1",158590,10640,160190,11120)
        cuts = [("via",u,10805,u+150,10955) for u in range(158675,160190,320)]
        def check(shapes):
            return row_contacts({row},{"VSS":([],shapes)})
        self.assertEqual(check([rail,land,*cuts]),{("VSS",*rail[1:]):row})
        self.assertEqual(check([("met1",*row[1:])]),{row:row})
        for bad in ([rail],[rail,*cuts],[land,*cuts],[rail,land,*cuts[:-1]],
                    [rail,land,*cuts,rail],[("met1",10120,10640,159610,11120)]):
            with self.assertRaises(ValueError):
                check(bad)

    def test_power_array(self):
        spec = ("+ VIARULE M1M2_PR + CUTSIZE 150 150  + LAYERS met1 via met2  "
                "+ CUTSPACING 170 170  + ENCLOSURE 85 165 55 85  + ROWCOL 1 5  ")
        boxes = cut_array(spec)
        self.assertEqual(boxes[:2],[("met1",-800,-240,800,240),("met2",-770,-160,770,160)])
        self.assertEqual([b[1]+75 for b in boxes[2:]],[-640,-320,0,320,640])

    def test_pin_via_and_patch(self):
        widths,vias = technology("""LAYER met2
  WIDTH 0.14 ;
END met2
LAYER met3
  WIDTH 0.3 ;
END met3
VIA M2M3_PR DEFAULT
  LAYER via2 ;
  RECT -0.1 -0.1 0.1 0.1 ;
  LAYER met2 ;
  RECT -0.14 -0.185 0.14 0.185 ;
  LAYER met3 ;
  RECT -0.165 -0.165 0.165 0.165 ;
END M2M3_PR
""")
        body = ("( g1 out ) ( g2 in ) + USE SIGNAL\n"
                "+ ROUTED met2 ( 230 340 ) M2M3_PR\n"
                "NEW met2 ( 230 340 ) ( * 1020 0 )\n"
                "NEW met3 ( 230 340 ) RECT ( -620 -150 0 150 ) ")
        counts = Counter()
        pins,items = paths("n",body,widths,vias,counts)
        self.assertEqual(pins,[("g1","out"),("g2","in")])
        self.assertEqual(items[0],("via2",130,240,330,440))
        self.assertEqual(items[-2:], [("met2",160,270,300,1020),("met3",-390,190,230,490)])
        self.assertEqual(counts,dict(vias=1,segments=1,patches=1))
        with self.assertRaisesRegex(ValueError,"Unsupported DEF wiring"):
            paths("n",body.replace("+ ROUTED","+ FIXED"),widths,vias,Counter())

    def test_diagonal_clearance(self):
        a = ("met3",88845,45050,89175,45380)
        b = ("met3",89320,45660,89620,46050)
        self.assertFalse(corners({"same":([], [a,b])}))
        hits = corners({"n862":([], [a]),"t865":([], [b])})
        self.assertEqual(len(hits),1)
        self.assertGreater(hits[0]["euclidean_nm"],300)
        self.assertEqual((hits[0]["dx_nm"],hits[0]["dy_nm"]),(145,280))
        self.assertFalse(corners({"n862":([], [a]),"t865":([], [b])},rule=280))


class EvidenceTest(unittest.TestCase):
    def report(self,tag):
        return json.loads((HERE/f"{tag}.json").read_text())

    def route(self,name):
        source = "compact_repairs" if name=="cut2_guide" else "compact_route"
        return json.loads((HERE.parent/source/(name+".json")).read_text())

    def test_distances(self):
        reports = self.report("corners")
        self.assertEqual([(q["route"],q["square_markers"],q["euclidean_markers"]) for q in reports],
                         [("dot4_tight",0,0),("cut2_tx2",2,0),("cut2_guide",0,0)])
        hit = reports[1]["closest_corner"]
        self.assertAlmostEqual(hypot(hit["dx_nm"],hit["dy_nm"]),hit["euclidean_nm"],places=4)
        for q in reports:
            routed = self.route(q["route"])
            self.assertEqual(q["def_sha256"],routed["sha256"]["routed.def"])

    def test_placement_only(self):
        q = self.report("placed/cut2_folded")
        route = self.route("diagnostics/cut2_folded")
        for key in ("graph.json","source.spice","cells.lef","inputs.json","placed.def"):
            self.assertEqual(q["sha256"][key],route["sha256"][key])
        self.assertFalse(route["routed"])
        self.assertEqual(q["scope"],"cells_and_power_only")
        self.assertEqual(q["footprint_um2"],43912.1152)
        self.assertEqual(q["placements"],1548)
        self.assertEqual(q["magic_errors"],0)
        self.assertEqual(q["sha256"]["folded.json"],digest(HERE.parent/"cell_shrink/folded.json"))
        self.assertEqual(q["sha256"]["narrow.json"],digest(HERE.parent/"autocell/narrow.json"))
        self.assertNotIn("routed.def",q["sha256"])
        self.assertFalse(any(v["below_gap"] or v.get("below_width") for v in q["spacing"].values()))
        contacts = q["conductors"]
        self.assertEqual(contacts["isolated_signal_terminals"],9082)
        self.assertEqual(contacts["probes"],22594)
        for rail in ("VDD","VSS"):
            self.assertEqual(contacts["power"][rail]["islands"],1)
            self.assertEqual(contacts["power"][rail]["pin_count"],1548)

    def test_registered_array_at_site_edge(self):
        routes = HERE.parent/"compile_io/evidence/routes"
        tag = "dot4_tx2_weak"
        audit = json.loads((routes/f"{tag}.json").read_text())
        with tarfile.open(routes/f"{tag}.tar.xz","r:xz") as archive:
            def get(name):
                raw = archive.extractfile(f"{tag}/{name}").read()
                self.assertEqual(sha256(raw).hexdigest(),audit["sha256"][name])
                return raw.decode()
            text = get("placed.def")
            sizes,_ = masters(get("cells.lef"))
        parts,_,nets,_ = parse(text,"")
        sites = supply_rows(text,parts,sizes)
        contacts = row_contacts(sites,nets)
        self.assertEqual(len(contacts),41)
        extensions = Counter((key[0],row[1]-key[1],key[3]-row[3])
                             for key,row in contacts.items() if key!=row)
        self.assertEqual(extensions,{("VSS",0,570):21})
        self.assertEqual(len(audit["rails"]["VSS"]["extensions"]),21)

    def test_compiled_layouts(self):
        examples = (("small_hd_wave",100,1188,184,4049,6336),
                    ("add8_wave",238,2345,417,9694,13752))
        for design,cells,mos,nets,probes,capacitances in examples:
            layout = self.report(f"compiled/{design}")
            placed = self.report(f"placed/{design}")
            evidence = HERE.parent/"compile_route/evidence/routes"
            route = json.loads((evidence/f"{design}.json").read_text())
            self.assertEqual(placed["sha256"]["placed.def"],route["sha256"]["placed.def"])
            self.assertEqual(placed["magic_errors"],0)
            self.assertEqual(placed["conductors"]["isolated_signal_terminals"]+2*cells,
                             layout["continuity"]["terminals"])
            self.assertEqual(layout["continuity"]["probes"],probes)
            cards = self.report(f"compiled/{design}_export")["cards"]
            self.assertEqual(cards["coupling"]+cards["supply"],capacitances)
            for suffix in ("","_guides","_place","_both"):
                name = design+suffix
                with self.subTest(name=name):
                    q = self.report(f"compiled/{name}")
                    r = json.loads((evidence/f"{name}.json").read_text())
                    self.assertEqual(q["compiled"]["design"],design)
                    self.assertEqual(q["placements"],cells)
                    self.assertEqual(q["masters"],r["counts"])
                    self.assertEqual(q["footprint_um2"],r["cell_area_um2"])
                    self.assertEqual(q["capacitor_proxies"]["count"],0)
                    self.assertEqual(q["mos_graph"]["drawn_fets"],mos)
                    self.assertEqual(q["mos_graph"]["named_nets"],nets)
                    self.assertEqual(q["continuity"]["distinct_conductors"],nets)
                    self.assertFalse(any(q["continuity"][k] for k in ("opens","shorts","missing")))
                    for rail in q["power"].values():
                        self.assertEqual((rail["pin_count"],rail["islands"]),(cells,1))
                    self.assertEqual((q["drc"]["magic"],q["drc"]["klayout_items"]),(0,0))
                    self.assertGreater(q["drc"]["klayout_categories"],0)
                    self.assertEqual(q["well_pairs"],self.report("folded_pairs"))
                    self.assertEqual(q["sha256"]["results.json"],r["results_sha256"])
                    for k in ("routed.def","cells.lef","graph.json","inputs.json","source.spice"):
                        self.assertEqual(q["sha256"][k],r["sha256"][k])
                    self.checked_export(q)

    def checked_export(self,q):
        name = q["design"]
        svg = HERE/"compiled"/f"{name}.svg"
        ET.parse(svg)
        self.assertEqual(q["sha256"][svg.name],digest(svg))
        exported = HERE/"compiled"/f"{name}_export.json"
        self.assertEqual(q["sha256"]["export.json"],digest(exported))
        e = json.loads(exported.read_text())
        self.assertEqual(e["cards"]["mos"],q["mos_graph"]["drawn_fets"])
        self.assertEqual(len(e["ports"]),q["ports"]+2)
        for k,v in e["sha256"].items():
            self.assertEqual(q["sha256"][k],v)

    def test_tx2_jog_repair(self):
        original = self.report("compiled/dot4_tx2_spread")
        fixed = self.report("compiled/dot4_tx2_square")
        path = HERE/"compiled/dot4_tx2_square_repairs.json"
        edits = json.loads(path.read_text())
        source = HERE/"compiled/dot4_tx2_spread.json"
        route = json.loads((HERE.parent/"compile_route/evidence/routes/dot4_tx2_spread.json").read_text())
        self.assertEqual(original["sha256"]["results.json"],route["results_sha256"])
        for key in ("routed.def","source.spice","cells.lef","inputs.json","graph.json"):
            self.assertEqual(original["sha256"][key],route["sha256"][key])
        self.assertEqual(original["sha256"]["routed.def"],edits["source_sha256"])
        self.assertEqual(fixed["sha256"]["routed.def"],edits["repaired_sha256"])
        self.assertEqual(fixed["sha256"]["repairs.json"],digest(path))
        self.assertEqual(fixed["corner_repair"],edits|{"source_report_sha256":digest(source)})
        edit, = edits["edits"]
        self.assertEqual((edit["net"],edit["shift_nm"],edit["axis"]),("t72",-25,"y"))
        self.assertEqual(edit["after_nm"],edit["before_nm"])
        for key in ("assembly","masters","route","continuity","mos_graph","compiled","power"):
            self.assertEqual(fixed[key],original[key])
        self.assertEqual(fixed["continuity"],dict(probes=25744,terminals=3062,
                         distinct_conductors=761,missing=[],opens=[],shorts=[]))
        self.assertEqual(fixed["mos_graph"]["drawn_fets"],4968)
        self.assertEqual(fixed["footprint_um2"],10978.0288)
        drc = original["drc"]
        self.assertEqual((drc["magic"],drc["magic_rules"],drc["euclidean"]),(2,["met3.2"],0))
        self.assertEqual(min(c["euclidean_nm"] for c in drc["met3_square_corners"]),310.8858)
        self.assertEqual((fixed["drc"]["magic"],fixed["drc"]["met3_square_corners"]),(0,[]))
        for report in (original,fixed):
            self.assertEqual(report["drc"]["klayout_items"],0)
            self.checked_export(report)

    def test_weak_compiled_adder(self):
        tag = "add8_wave_weak_place"
        layout = self.report("compiled/"+tag)
        route = json.loads((HERE.parent/f"compile_route/evidence/routes/{tag}.json").read_text())
        self.assertEqual(layout["compiled"]["profile"],"weak")
        self.assertEqual(layout["masters"],route["counts"])
        self.assertEqual(layout["footprint_um2"],route["cell_area_um2"])
        self.assertEqual(layout["sha256"]["results.json"],route["results_sha256"])
        for key in ("routed.def","graph.json","source.spice","cells.lef","inputs.json"):
            self.assertEqual(layout["sha256"][key],route["sha256"][key])
        for suffix in ("json","lef","spice"):
            name = f"boost_power/weak.{suffix}"
            self.assertEqual(layout["sha256"][name],digest(HERE.parent/name))
        self.assertEqual(layout["well_pairs"]["errors"],0)
        self.assertEqual(layout["placements"],238)
        self.assertEqual(layout["mos_graph"]["drawn_fets"],2103)
        self.assertEqual(layout["continuity"]["distinct_conductors"],417)
        self.assertEqual(layout["continuity"]["probes"],9477)
        self.assertFalse(any(layout["continuity"][k] for k in ("opens","shorts","missing")))
        self.assertEqual((layout["drc"]["magic"],layout["drc"]["klayout_items"]),(0,0))
        self.checked_export(layout)

    def test_registered_operation_mask(self):
        tag = "rv32_surf_operation_reg"
        original = self.report("compiled/"+tag)
        folder = HERE.parent/"compile_io/evidence/routes"
        route = json.loads((folder/"rv32_exec.json").read_text())
        self.assertEqual(original["masters"],route["counts"])
        self.assertEqual(original["footprint_um2"],route["cell_area_um2"])
        self.assertEqual(original["placements"],1864)
        self.assertEqual(original["mos_graph"]["drawn_fets"],21898)
        self.assertEqual(original["continuity"]["distinct_conductors"],3091)
        self.assertEqual(original["continuity"]["probes"],87191)
        self.assertEqual(original["drc"]["klayout_rules"],{"m2.7":1})
        self.assertEqual(original["drc"]["hd_boxes"]["additional"]["met2.7"],1)
        self.assertEqual(original["drc"]["magic"],5225)
        manifest = self.report("compiled/rv32_exec_filled_repairs")
        self.assertEqual(digest(HERE/f"compiled/{tag}.json"),manifest["source_report_sha256"])
        self.assertEqual(manifest["original_gds_sha256"],original["sha256"][tag+".gds"])
        self.assertEqual(manifest["source_sha256"],original["sha256"]["routed.def"])
        with tarfile.open(folder/"rv32_exec.tar.xz","r:xz") as files:
            for key in ("routed.def","graph.json","cells.lef","source.spice","inputs.json","results.json"):
                expected = route["results_sha256"] if key=="results.json" else route["sha256"][key]
                data = files.extractfile("rv32_exec/"+key).read()
                self.assertEqual(sha256(data).hexdigest(),expected)
                self.assertEqual(original["sha256"][key],expected)
                if key=="routed.def":
                    repaired = patch_metal(data.decode(),manifest["edits"])
                    self.assertEqual(sha256(repaired.encode()).hexdigest(),manifest["repaired_sha256"])
        edit, = manifest["edits"]
        self.assertEqual((edit["net"],edit["added_nm2"]),("n1040",112850))
        self.assertLess(edit["added_nm2"],manifest["min_area_nm2"])

        repaired = self.report("compiled/rv32_exec_filled")
        self.assertEqual(repaired["hole_fill"],manifest)
        self.assertEqual(repaired["sha256"]["routed.def"],manifest["repaired_sha256"])
        for file,suffix in (("repairs.json","repairs.json"),("verify.log","delta.txt")):
            self.assertEqual(repaired["sha256"][file],digest(HERE/f"compiled/rv32_exec_filled_{suffix}"))
        for key in ("masters","compiled","assembly","power","mos_graph","spacing","well_pairs"):
            self.assertEqual(original[key],repaired[key])
        for data in (original,repaired):
            self.assertTrue(data["registered_diagnostic"])
            self.assertFalse(any(data["continuity"][k] for k in ("opens","shorts","missing")))
            self.assertEqual(data["continuity"]["terminals"],11725)
            for rail in data["power"].values():
                self.assertEqual((rail["islands"],rail["pin_count"]),(1,1864))
            svg = data["design"]+".svg"
            self.assertEqual(data["sha256"][svg],digest(HERE/"compiled"/svg))
        self.assertEqual(repaired["route"],original["route"]|{"patches":original["route"]["patches"]+1})
        self.assertEqual(repaired["continuity"],original["continuity"]|{"probes":87192})
        self.assertEqual(repaired["drc"]["klayout_items"],0)
        self.assertEqual(repaired["drc"]["magic"],5224)
        default = repaired["drc"]["hd_boxes"]
        self.assertEqual(default["exact_matches"],12952)
        self.assertEqual(default["additional"],{"li.3":44,"li.c2":24,"met1.2":42})
        self.assertEqual(default["by_rule"]|{"met2.7":1},original["drc"]["hd_boxes"]["by_rule"])
        audit = self.report("compiled/rv32_exec_filled_access")
        self.assertEqual(audit["assembly_sha256"],digest(HERE/"compiled/rv32_exec_filled.json"))
        self.assertEqual(audit["square"]["matched"],default["exact_matches"])
        self.assertEqual(audit["square"]["additional"],default["additional"])
        self.assertEqual(audit["euclidean"]["magic_errors"],0)
        self.assertLess(max(event["cut_gap_nm"] for event in audit["square"]["locations"]),270)
        detail = ET.parse(HERE/"compiled/rv32_exec_filled_detail.svg")
        self.assertIn(edit["net"],"".join(detail.getroot().itertext()))

    def test_automatic_mapping(self):
        q = self.report("compiled/small_hd_wave_search")
        route = json.loads((HERE.parent/"compile_route/evidence/search/route.json").read_text())
        self.assertEqual(q["sha256"]["results.json"],route["results_sha256"])
        self.assertEqual(q["sha256"]["routed.def"],route["sha256"]["routed.def"])
        self.assertEqual(q["masters"],route["counts"])
        self.assertEqual(q["placements"],82)
        self.assertEqual(q["footprint_um2"],2322.2272)
        self.assertEqual(q["mos_graph"]["drawn_fets"],1035)
        self.assertEqual(q["continuity"]["distinct_conductors"],154)
        self.assertEqual(q["continuity"]["probes"],3496)
        self.assertFalse(any(q["continuity"][k] for k in ("opens","shorts","missing")))
        self.assertEqual((q["drc"]["magic"],q["drc"]["klayout_items"]),(0,0))
        self.checked_export(q)

    def test_reserved_designs(self):
        for name,cells,mos,nets,probes,checksum in (
                ("delta5x3",126,1126,205,4198,"8e70f6236fd12795b2daad22ed0db453611a1608768c1baf3cff670793a71642"),
                ("swap3",101,888,165,3296,"ef4d81dd10b6b2292eeaf0c681c633aa197c4c7008fbca5d746dbf9b210fe9e0")):
            q = self.report(f"compiled/{name}_wave")
            self.assertEqual(q["sha256"]["routed.def"],checksum)
            route = HERE.parents[2]/"wave-lab/reports/surfing/scale/evidence"/name/"route.json"
            if route.exists():
                archive = json.loads(route.read_text())
                self.assertEqual(checksum,archive["sha256"]["routed.def"])
                self.assertEqual(q["sha256"]["results.json"],archive["results_sha256"])
            self.assertEqual(q["placements"],cells)
            self.assertEqual(q["mos_graph"]["drawn_fets"],mos)
            self.assertEqual(q["mos_graph"]["named_nets"],nets)
            self.assertEqual(q["continuity"]["distinct_conductors"],nets)
            self.assertEqual(q["continuity"]["probes"],probes)
            self.assertFalse(any(q["continuity"][k] for k in ("opens","shorts","missing")))
            self.assertEqual((q["drc"]["magic"],q["drc"]["klayout_items"]),(0,0))
            self.checked_export(q)

    def checked_dot(self,tag,source,area,capacitors):
        route = json.loads((HERE.parent/source).read_text())
        q = self.report(tag)
        self.assertEqual(q["masters"],route["counts"])
        self.assertEqual(q["placements"],387)
        self.assertAlmostEqual(q["footprint_um2"],area)
        self.assertEqual(q["capacitor_proxies"],dict(count=0,area_um2=0,schematic_ff=0))
        self.assertEqual(q["mos_graph"],dict(drawn_fets=4968,named_nets=761,internal_nets=1382))
        for name in ("cells.lef","routed.def","source.spice"):
            self.assertEqual(q["sha256"][name],route["sha256"][name])
        svg = HERE/f"{tag}.svg"
        ET.parse(svg)
        self.assertEqual(q["sha256"][svg.name],digest(svg))
        self.assertGreater(q["drc"]["klayout_categories"],0)
        self.assertEqual(q["drc"]["klayout_items"],0)
        nets = q["continuity"]
        self.assertFalse(nets["missing"] or nets["shorts"] or nets["opens"])
        self.assertEqual(nets["distinct_conductors"],q["mos_graph"]["named_nets"])
        for rail in q["power"].values():
            self.assertEqual((rail["islands"],rail["pin_count"]),(1,387))
        exp = self.report(tag+"_export")
        self.assertEqual(exp["sha256"][tag+".spice"],q["sha256"][tag+".spice"])
        self.assertEqual(exp["sha256"]["graph.json"],route["sha256"]["graph.json"])
        self.assertEqual(exp["cards"]["mos"],q["mos_graph"]["drawn_fets"])
        self.assertEqual(exp["cards"]["coupling"]+exp["cards"]["supply"],capacitors)
        self.assertEqual(len(exp["ports"]),q["ports"]+2)
        return q

    def test_padfree(self):
        q = self.checked_dot("padfree","padfree/dot4_padfree.json",12844.8192,34690)
        drc = q["drc"]
        self.assertEqual((drc["magic"],drc["euclidean"]),(2,0))
        self.assertEqual(drc["magic_rules"],["met3.2"])
        self.assertAlmostEqual(min(x["euclidean_nm"] for x in drc["met3_square_corners"]),
                               hypot(145,270),places=4)

    def test_packed(self):
        for tag,count,probes in (("pack134",37197,25229),("pack134_guide",37140,25538)):
            q = self.checked_dot(tag,f"pack_rows/dot4_{tag}.json",12844.8192,count)
            self.assertEqual(q["drc"]["magic"],0)
            self.assertEqual(q["drc"]["met3_square_corners"],[])
            self.assertEqual(q["continuity"]["probes"],probes)

    def test_folded_pairs(self):
        from check import folded_equivalence
        folded_equivalence()
        q = self.report("folded_pairs")
        expected = set()
        for source,key in (("autocell","tight"),("autocell","narrow"),("cell_shrink","folded")):
            path = HERE.parent/source/f"{key}.json"
            self.assertEqual(q["inputs"][path.name],digest(path))
            expected.update(json.loads(path.read_text())["cells"])
        self.assertEqual(q["masters"],sorted(expected))
        self.assertEqual(q["gaps_nm"],[0,460,920,1380])
        self.assertEqual(q["tested"],len(expected)**2*4*len(q["gaps_nm"]))
        self.assertEqual(q["errors"],0)
        self.assertEqual(q["with_trim"],900)
        self.assertEqual(q["rules_nm"],{"nwell.1":840,"nwell.2a":1270,"difftap.8":180,"difftap.9":340})

    def test_folded(self):
        q = self.checked_dot("folded","compact_route/folded/dot4_folded.json",10978.0288,38250)
        self.assertEqual(q["well_pairs"],self.report("folded_pairs"))
        self.assertEqual(q["assembly"]["diagonal_93_bridges"],8)
        self.assertEqual(q["assembly"]["stepped_wells"]["occupied_nm2"],10978028800)
        self.assertEqual(q["continuity"]["probes"],25867)
        drc = q["drc"]
        self.assertEqual((drc["magic"],drc["euclidean"]),(2,0))
        self.assertEqual(drc["magic_rules"],["met3.2"])
        fix = self.report("folded_repair")
        self.assertEqual(fix["source_sha256"],q["sha256"]["routed.def"])
        change, = fix["edits"]
        self.assertEqual((change["net"],change["axis"],change["shift_nm"]),("t157","y",-10))
        self.assertEqual(change["before_nm"],change["after_nm"])
        fixed = self.report("folded_square")
        self.assertEqual(fixed["sha256"]["routed.def"],fix["repaired_sha256"])
        for key in ("mos_graph","continuity","footprint_um2","masters","well_pairs"):
            self.assertEqual(fixed[key],q[key])
        self.assertEqual(fixed["drc"]["met3_square_corners"],[])
        self.assertEqual((fixed["drc"]["magic"],fixed["drc"]["klayout_items"]),(0,0))
        self.assertEqual(fixed["sha256"]["folded_square.svg"],digest(HERE/"folded_square.svg"))
        extraction = self.report("folded_square_export")
        self.assertEqual(extraction["sha256"]["folded_square.spice"],fixed["sha256"]["folded_square.spice"])
        self.assertEqual(extraction["cards"],self.report("folded_export")["cards"])

    def test_mixed_diagnostic(self):
        q = self.report("mixed")
        routed = json.loads((HERE.parent/"registered_route/dot4_reg.json").read_text())["route"]
        for file in ("routed.def","cells.lef","source.spice"):
            self.assertEqual(q["sha256"][file],routed["sha256"][file])
        for file in ("hd.sha256","mixed.svg"):
            self.assertEqual(q["sha256"][file],digest(HERE/file))
        self.assertTrue(q["registered_diagnostic"])
        self.assertEqual(q["mos_graph"],dict(drawn_fets=7794,named_nets=892,internal_nets=1853))
        self.assertEqual(q["continuity"]["probes"],28671)
        self.assertFalse(any(q["continuity"][k] for k in ("missing","shorts","opens")))
        self.assertEqual((q["drc"]["magic"],q["drc"]["klayout_items"]),(2840,0))
        boxes = q["drc"]["hd_boxes"]
        self.assertEqual(boxes["exact_matches"],6174)
        self.assertEqual(boxes["additional"],{"LU.2":290,"LU.3":284,"li.3":6,"li.c2":4,"met1.2":12})
        self.assertEqual(boxes["listed_boxes"],boxes["exact_matches"]+sum(boxes["additional"].values()))

    def test_registered_compiler_routes(self):
        for name,cells,mos,probes,regions,extra in (
                ("small_hd_wave",196,3392,6618,1858,28),("add8_wave",313,3964,11461,1306,30)):
            tag = name+"_reg"
            q = self.report("compiled/"+tag)
            route = json.loads((HERE.parent/f"compile_io/evidence/routes/{name}.json").read_text())
            self.assertTrue(q["registered_diagnostic"])
            self.assertEqual(q["sha256"]["results.json"],route["results_sha256"])
            for key in ("routed.def","graph.json","source.spice","cells.lef"):
                self.assertEqual(q["sha256"][key],route["sha256"][key])
            self.assertEqual(q["sha256"][tag+".svg"],digest(HERE/f"compiled/{tag}.svg"))
            self.assertEqual(q["placements"],cells)
            self.assertEqual(q["mos_graph"]["drawn_fets"],mos)
            self.assertEqual(q["mos_graph"]["named_nets"],q["continuity"]["distinct_conductors"])
            self.assertEqual(q["continuity"]["probes"],probes)
            self.assertFalse(any(q["continuity"][k] for k in ("opens","shorts","missing")))
            self.assertEqual(q["drc"]["klayout_items"],0)
            self.assertEqual(q["drc"]["magic"],regions)
            access = self.report(f"compiled/{tag}_access")
            self.assertEqual(access["assembly_sha256"],digest(HERE/f"compiled/{tag}.json"))
            self.assertEqual(len(access["isolated_masters"]),8)
            self.assertEqual(access["orientations"],["N","FN","FS","S"])
            self.assertEqual(access["euclidean"]["magic_errors"],0)
            square = access["square"]
            self.assertEqual(square["magic_errors"],regions)
            self.assertEqual(square["additional"],q["drc"]["hd_boxes"]["additional"])
            self.assertEqual(square["listed_boxes"]-square["matched"],extra)
            self.assertEqual(sum(e["count"] for e in square["locations"]),extra)
            for event in square["locations"]:
                self.assertIn(event["rule"],("li.3","li.c2","met1.2"))
                self.assertLess(event["cut_gap_nm"],270)

    def test_registered_weak_masks(self):
        routes = HERE.parent/"compile_io/evidence/routes"
        cases = (("dot4_tx2_weak","dot4_tx2_weak",7623,887,29336,2462,36),
                 ("fec4_wave","fec4_wave_reg",6069,553,15418,3028,32))
        for name,tag,mos,nets,probes,regions,extra in cases:
            with self.subTest(route=name):
                audit = json.loads((routes/f"{name}.json").read_text())
                q = self.report("compiled/"+tag)
                self.assertTrue(q["registered_diagnostic"])
                self.assertEqual(q["compiled"]["profile"],"weak")
                self.assertEqual(q["compiled"]["design"],audit["design"])
                self.assertEqual(q["masters"],audit["counts"])
                self.assertEqual(q["footprint_um2"],audit["cell_area_um2"])
                self.assertEqual(q["sha256"]["results.json"],audit["results_sha256"])
                with tarfile.open(routes/f"{name}.tar.xz","r:xz") as archive:
                    for file in ("inputs.json","graph.json","routed.def","source.spice","cells.lef","results.json"):
                        data = archive.extractfile(f"{name}/{file}").read()
                        self.assertEqual(q["sha256"][file],sha256(data).hexdigest())
                for suffix in ("lef","spice","json"):
                    file = "boost_power/weak."+suffix
                    self.assertEqual(q["sha256"][file],digest(HERE.parent/file))
                svg = HERE/f"compiled/{tag}.svg"
                ET.parse(svg)
                self.assertEqual(q["sha256"][svg.name],digest(svg))
                self.assertEqual(q["well_pairs"]["errors"],0)
                self.assertEqual(q["mos_graph"]["drawn_fets"],mos)
                self.assertEqual(q["mos_graph"]["named_nets"],nets)
                self.assertEqual(q["continuity"]["distinct_conductors"],nets)
                self.assertEqual(q["continuity"]["probes"],probes)
                self.assertFalse(any(q["continuity"][k] for k in ("opens","shorts","missing")))
                for rail in q["power"].values():
                    self.assertEqual((rail["islands"],rail["pin_count"]),(1,audit["physical_cells"]))
                self.assertEqual((q["drc"]["magic"],q["drc"]["klayout_items"]),(regions,0))
                boxes = q["drc"]["hd_boxes"]
                self.assertEqual(boxes["listed_boxes"]-boxes["exact_matches"],extra)
                self.assertFalse(boxes["missing_from_assembly"])

    def test_hd_banks(self):
        q = self.report("banks")
        self.assertEqual(q["hd_files_sha256"],digest(HERE/"hd.sha256"))
        self.assertEqual(q["placement_sha256"],digest(HERE/"bank_sites.json"))
        self.assertEqual(q["logic"],352)
        self.assertEqual(max(row["max_x_to_tap_nm"] for row in q["rows"]),10120)
        comparison = q["box_comparison"]
        self.assertEqual(comparison["listed_boxes"],13068)
        self.assertEqual(comparison["exact_matches"],comparison["listed_boxes"])
        self.assertFalse(comparison["additional"] or comparison["missing_from_assembly"])

    def test_physical_evidence(self):
        for tag,profile,repeat in (("dot4","dot4_tight",1),("tile","cut2_guide",4)):
            q = self.report(tag)
            routed = self.route(profile)
            self.assertEqual(q["masters"],routed["counts"])
            self.assertEqual(q["placements"],415*repeat)
            self.assertEqual(q["capacitor_proxies"]["count"],28*repeat)
            self.assertAlmostEqual(q["footprint_um2"],13207.6672*repeat)
            self.assertEqual(q["mos_graph"]["drawn_fets"],4968*repeat)
            for key in ("routed.def","cells.lef"):
                self.assertEqual(q["sha256"][key],routed["sha256"][key])
            for key in ("tight","narrow"):
                name = key+".json"
                self.assertEqual(q["sha256"][name],digest(HERE.parent/"autocell"/name))
            svg = HERE/(tag+".svg")
            ET.parse(svg)
            self.assertEqual(q["sha256"][svg.name],digest(svg))
            self.assertGreater(q["drc"]["raw"],0)
            self.assertGreater(q["drc"]["klayout_categories"],0)
            self.assertEqual((q["drc"]["magic"],q["drc"]["klayout_items"]),(0,0))
            self.assertEqual(q["drc"]["met3_square_corners"],[])
            nets = q["continuity"]
            self.assertGreater(nets["probes"],nets["terminals"])
            self.assertEqual(nets["distinct_conductors"],q["mos_graph"]["named_nets"])
            self.assertFalse(nets["missing"] or nets["shorts"] or nets["opens"])
            self.assertEqual(len(q["spacing"]),11)
            for row in q["spacing"].values():
                self.assertEqual(row["below_gap"],0)
                self.assertEqual(row.get("below_width",0),0)
            for rail in ("VSS","VDD"):
                self.assertEqual(q["power"][rail]["pin_count"],q["placements"])
                self.assertEqual(q["power"][rail]["islands"],1)


if __name__ == "__main__":
    unittest.main()
