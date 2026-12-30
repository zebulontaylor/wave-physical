"""Exercise route budgets, proof replay and extracted-cost ranking offline."""

from pathlib import Path
import shutil
from subprocess import CalledProcessError
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.single_rail import generic, generic_physical as physical, generic_tree
from surfing.single_rail import map as mapper, route


LIBERTY = route.OPENROAD / "test/sky130hd" / mapper.TT
TOOLS = LIBERTY.is_file() and all(shutil.which(cmd) for cmd in ("sta", "yosys", "yosys-abc"))


class PhysicalTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.out = self.root / "physical"

    def test_failed_route_consumes_budget_and_retries_without_hooks(self):
        design = dict(sha256={"mapped.v": "mapping"})
        failure = CalledProcessError(7, "route.py")
        with patch.object(physical, "digest", return_value="platform"), \
                patch.object(physical, "_stage", return_value=design), \
                patch.object(physical, "_plans") as plans, \
                patch.object(physical.closure, "_route", side_effect=failure) as launch:
            result = physical.run(self.out, [self.root / "first", self.root / "second"],
                                  routes=2, rtl=[], interface={}, liberty=LIBERTY)
        self.assertEqual(result["ranked"], [])
        self.assertEqual(result["routes_used"], 2)
        self.assertEqual(launch.call_count, 2)
        plans.assert_called_once()
        self.assertEqual([r["returncode"] for r in result["rejected"]], [7, 7])
        self.assertEqual([r["wave"] for r in result["rejected"]], [True, False])
        self.assertEqual(result, physical.closure._read(self.out / "physical.json"))

    def test_rank_only_clean_routes_and_keep_the_better_parent(self):
        def stage(folder, source, edit, *args):
            folder.mkdir()
            return dict(sha256={"mapped.v": source.name if edit is None else edit})

        def rescore(folder, design, *args):
            scores = {"first": 8, "edited": 9, "second": 5}
            name = design["sha256"]["mapped.v"]
            return dict(score=scores[name]), [], {}

        with patch.object(physical, "digest", return_value="platform"), \
                patch.object(physical, "_stage", side_effect=stage), \
                patch.object(physical, "_plans"), patch.object(physical.closure, "_route"), \
                patch.object(physical, "_rescore", side_effect=rescore), \
                patch.object(physical, "_proposals", return_value=[(7, "edit", "edited")]):
            result = physical.run(self.out, [self.root / "first", self.root / "second"],
                                  routes=3, rtl=[], interface={}, liberty=LIBERTY)
        self.assertEqual([r["score"] for r in result["variants"]], [5, 8, 9])
        self.assertEqual(result["ranked"], [str(self.out / f"attempt_{i}") for i in (2, 0, 1)])
        self.assertEqual(result["variants"][-1]["source"], str(self.out / "attempt_0"))

    @unittest.skipUnless(TOOLS, "needs the SKY130 HD platform, OpenSTA, Yosys and ABC")
    def test_reprove_edits_and_reject_changed_inputs(self):
        rtl = self.root / "kernel.sv"
        rtl.write_text("""module kernel(input [3:0] a, input unused, output [1:0] y);
assign y = {a[0] ^ a[2], a[1] ^ a[3]};
endmodule
""")
        search = self.root / "search"
        result = generic.compile_rtl(search, [rtl], "kernel", liberty=LIBERTY, banks=(1,),
                                     rounds=0, lowerings=["abc"])
        source = search / "candidate_0"
        interface = result["interface"]
        design = physical._check_proof(source, [rtl], interface, LIBERTY)
        bounds = physical.generic_schedule.estimate(source, liberty=LIBERTY)
        _, edit = next(generic_tree.variants(design, liberty=LIBERTY, bounds=bounds))
        edit.pop("sha256", None)
        new = physical._stage(self.out, source, edit, [rtl], interface, LIBERTY)
        self.assertNotEqual(new["sha256"]["mapped.v"], design["sha256"]["mapped.v"])
        physical._plans(self.out, new, LIBERTY)
        place = physical.closure._read(self.out / "wave_place.json")
        spacing = physical.closure._read(self.out / "wave_route.json")
        self.assertEqual(place["relay_weights"], spacing["relay_weights"])
        self.assertEqual(len(place["bounds"][0]["relays"]), 2)
        self.assertEqual(spacing["mapped_sha256"], new["sha256"]["mapped.v"])
        with (self.out / "mapped.v").open("a") as stream:
            stream.write("\n")
        with self.assertRaisesRegex(ValueError, "mapped.v"):
            physical._check_proof(self.out, [rtl], interface, LIBERTY)
