from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from screen import clock_ranges, dump, inventory
from share_delays import sequences, share
from trial import apply_edits, CORNERS, fingerprints, PREFIX, verify_capture_clocks, verify_hashes, windows
from incremental import changes, geometry

TOP = "test_block_wave"
BUFFER = PREFIX + "dlygate4sd3_1"
SHORT = PREFIX + "buf_1"
DELAY = dict(sink="first/A", cell=BUFFER, count=2)


def flop(data, q):
    return dict(type=PREFIX + "dfxtp_1", connections=dict(CLK=[2], D=[data], Q=[q]),
                port_directions=dict(CLK="input", D="input", Q="output"))


def fixture():
    cells = {"launch": flop(3, 4), "capture": flop(6, 7)}
    for name, bit in (("first", 5), ("second", 6)):
        cells[name] = dict(type=PREFIX + "xor2_1", connections=dict(A=[4], B=[4], X=[bit]),
                           port_directions=dict(A="input", B="input", X="output"))
    mod = dict(cells=cells, netnames={"data": {"bits": [3, 4, 5, 6, 7]}},
               ports={"clk": dict(direction="input", bits=[2]),
                      "data": dict(direction="input", bits=[3]),
                      "q": dict(direction="output", bits=[7])})
    return {"modules": {TOP: mod, BUFFER: {}, SHORT: {},
                        PREFIX + "xor2_2": {}, PREFIX + "inv_1": {}}}


def apply(netlist, *edits, expected_hash="abc"):
    plan = dict(top=TOP, mapped_sha256=expected_hash, edits=list(edits))
    apply_edits(netlist, plan, TOP, "abc")


class TrialTest(unittest.TestCase):
    def test_replacement_plan_reuses_only_unchanged_connections(self):
        before, after = fixture(), fixture()
        apply(before, DELAY, dict(instance="second", resize=PREFIX + "xor2_2"))
        replacement = dict(DELAY, count=1, also=["second/A"])
        apply(after, replacement)
        old = before["modules"][TOP]
        new = after["modules"][TOP]
        self.assertEqual(list(changes(old, new, dict(edits=[replacement]))), [
            ("remove", "wp_delay_0_1"),
            ("resize", "second", PREFIX + "xor2_1"),
            ("connect", "first", "A", "wp_delay_0_0", "X"),
            ("connect", "second", "A", "wp_delay_0_0", "X"),
        ])
        self.assertEqual(list(changes(new, old, dict(edits=[DELAY]))), [
            ("resize", "second", PREFIX + "xor2_2"),
            ("insert", "wp_delay_0_1", BUFFER, "first"),
            ("connect", "first", "A", "wp_delay_0_1", "X"),
            ("connect", "second", "A", "launch", "Q"),
            ("connect", "wp_delay_0_1", "A", "wp_delay_0_0", "X"),
        ])

    def test_geometry_excludes_fillers_taps_and_power(self):
        with TemporaryDirectory() as tmp:
            layout = Path(tmp) / "routed.def"
            layout.write_text(f"""DESIGN {TOP} ;
COMPONENTS 3 ;
    - first {SHORT} + PLACED ( 100 200 ) FS ;
    - fill {PREFIX}fill_4 + SOURCE DIST + PLACED ( 200 200 ) FS ;
    - tap {PREFIX}tapvpwrvgnd_1 + FIXED ( 300 200 ) FS ;
END COMPONENTS
SPECIALNETS 1 ;
    - VDD + ROUTED met5 ( 0 0 ) ( * 100 ) ;
END SPECIALNETS
NETS 2 ;
    - unused ( first X ) + USE SIGNAL ;
    - data ( first A ) + USE SIGNAL
      + ROUTED met1 ( 100 200 ) ( * 300 )
      NEW met1 ( 100 300 ) M1M2_PR ;
END NETS
END DESIGN
""")
            cells, routes = geometry(layout)
            self.assertEqual(cells, {"first": (SHORT, "( 100 200 ) FS")})
            self.assertEqual(routes, {"data": "met1 ( 100 200 ) ( * 300 )\n      NEW met1 ( 100 300 ) M1M2_PR"})

    def test_capture_chain_is_ordered_and_exclusive(self):
        mapped = fixture()["modules"][TOP]
        routed = fixture()["modules"][TOP]
        cells = routed["cells"]
        for i in range(2):
            cells[f"wp_capture_delay_{i}"] = dict(
                type=PREFIX + "clkbuf_8", connections={"A": [2 if i == 0 else 8], "X": [8+i]},
                port_directions={"A": "input", "X": "output"})
        cells["capture"]["connections"]["CLK"] = [9]
        verify_capture_clocks(mapped, routed, 2, 8)
        with self.assertRaisesRegex(ValueError, "inventory"):
            verify_capture_clocks(mapped, routed, 2, 1)
        cells["launch"]["connections"]["CLK"] = [9]
        with self.assertRaisesRegex(ValueError, "wrong capture clock"):
            verify_capture_clocks(mapped, routed, 2, 8)
        cells["launch"]["connections"]["CLK"] = [2]
        cells["capture"]["connections"]["CLK"] = [8]
        with self.assertRaisesRegex(ValueError, "wrong capture clock"):
            verify_capture_clocks(mapped, routed, 2, 8)

    def test_chain_moves_exactly_one_fanout_and_preserves_bit_order(self):
        netlist = fixture()
        apply(netlist, DELAY, dict(instance="second", resize=PREFIX + "xor2_2"))
        cells = netlist["modules"][TOP]["cells"]
        self.assertEqual(cells["wp_delay_0_0"]["connections"], dict(A=[4], X=[8]))
        self.assertEqual(cells["wp_delay_0_1"]["connections"], dict(A=[8], X=[9]))
        self.assertEqual(cells["first"]["connections"], dict(A=[9], B=[4], X=[5]))
        self.assertEqual(cells["second"]["connections"], dict(A=[4], B=[4], X=[6]))
        self.assertEqual(cells["second"]["type"], PREFIX + "xor2_2")
        with TemporaryDirectory() as tmp:
            dump(Path(tmp) / "mapped.json", netlist)
            ends, logic, clocks = inventory(Path(tmp), TOP, (1, 1, 0))
            self.assertEqual(ends, {"capture/D"})
            self.assertEqual(clocks, {"launch/CLK", "capture/CLK"})
            self.assertEqual(logic, {"wp_delay_0_0/X", "wp_delay_0_1/X", "first/X", "second/X"})

    def test_invalid_plan(self):
        with self.assertRaisesRegex(ValueError, "does not match"):
            apply(fixture(), DELAY, expected_hash="stale")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            apply(fixture(), DELAY, DELAY)
        with self.assertRaisesRegex(ValueError, "original sink"):
            apply(fixture(), DELAY, dict(DELAY, sink="wp_delay_0_0/A"))
        for edit in [dict(DELAY, count=n) for n in (0, -1, True, 0.2)] + [
                dict(DELAY, cell=PREFIX + "inv_1"), dict(DELAY, sink="launch/CLK"),
                dict(DELAY, sink="launch/D"), dict(DELAY, sink="first/X"),
                dict(instance="second", resize=PREFIX + "inv_1")]:
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                apply(fixture(), edit)

    def test_taps_and_mixed_segments(self):
        netlist = fixture()
        apply(netlist, dict(DELAY, also=["second/A"]), dict(DELAY, count=1),
              dict(DELAY, cell=SHORT, count=1), dict(DELAY, count=1))
        cells = netlist["modules"][TOP]["cells"]
        self.assertEqual(cells["second"]["connections"]["A"], [9])
        self.assertEqual(cells["wp_delay_1_0"]["connections"]["A"], [9])
        self.assertEqual(cells["wp_delay_2_0"]["type"], SHORT)
        self.assertEqual(cells["first"]["connections"]["A"], [12])
        self.assertEqual(cells["first"]["connections"]["B"], [4])

    def test_shared_segments_require_unique_loads_and_one_current_driver(self):
        for also in ("second/A", ["first/A"], ["second/A", "second/A"], ["capture/D"]):
            with self.subTest(also=also), self.assertRaises(ValueError):
                apply(fixture(), dict(DELAY, also=also))
        with self.assertRaisesRegex(ValueError, "share a driver"):
            apply(fixture(), DELAY, dict(DELAY, also=["second/A"]))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            apply(fixture(), dict(DELAY, also=["second/A"]),
                  dict(DELAY, sink="second/A", also=["first/A"]))

    def test_sharing_preserves_chains_and_bounds_group_size(self):
        plan = dict(top=TOP, mapped_sha256="abc", edits=[
            DELAY, dict(DELAY, sink="second/A", count=3),
            dict(DELAY, sink="first/B", count=3),
            dict(DELAY, sink="first/B", cell=SHORT, count=1),
            dict(DELAY, sink="capture/D"), dict(instance="second", resize=PREFIX + "xor2_2")])
        for limit, count in [(None, 6), (2, 8), (1, 11)]:
            with self.subTest(limit=limit):
                shared = share(plan, fixture(), "abc", limit)
                self.assertEqual(sequences(shared), sequences(plan))
                self.assertEqual(shared["edits"][0], plan["edits"][-1])
                self.assertEqual(sum(e.get("count", 0) for e in shared["edits"]), count)
                self.assertTrue(all(len(e.get("also", [])) < (limit or 3)
                                    for e in shared["edits"]))
        with self.assertRaisesRegex(ValueError, "max_loads"):
            share(plan, fixture(), "abc", 0)

    def test_clock_ranges_bound_every_launch_to_capture_pair(self):
        with TemporaryDirectory() as tmp:
            report = Path(tmp) / "clock.tsv"
            clocks = {"a/CLK", "b/CLK", "out/CLK"}
            report.write_text("pin\trise_min_ns\trise_max_ns\n"
                              "a/CLK\t1.5\t1.5101\nb/CLK\t1.4928\t1.498\n"
                              "out/CLK\t0.5558\t0.5671\n")
            result = clock_ranges(report, clocks, {"out/D"})
            self.assertEqual(result["launch_minus_capture_min_ps"], 924)
            self.assertEqual(result["launch_minus_capture_max_ps"], 956)
            with self.assertRaisesRegex(ValueError, "unexpected"):
                clock_ranges(report, clocks - {"b/CLK"}, {"out/D"})
            with report.open("a") as f:
                f.write("a/CLK\t0.5\t0.9\n")
            with self.assertRaisesRegex(ValueError, "repeated"):
                clock_ranges(report, clocks, {"out/D"})

    def test_wave_rejects_midpoint_even_if_requested(self):
        netlist = fixture()
        netlist["modules"][TOP]["cells"]["extra"] = flop(4, 8)
        with TemporaryDirectory() as tmp:
            dump(Path(tmp) / "mapped.json", netlist)
            with self.assertRaisesRegex(ValueError, "midpoint"):
                inventory(Path(tmp), TOP, (1, 1, 1))

    def test_reject_mutated_inputs(self):
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "data.sv"
            source.write_text("first")
            expected = fingerprints([source])
            verify_hashes([source], expected)
            source.write_text("second")
            with self.assertRaisesRegex(ValueError, "changed"):
                verify_hashes([source], expected)

    def test_pulse_can_close_a_data_window(self):
        summary = dict(corners={c: dict(pulse=dict(min_period_ps=600)) for c in CORNERS})
        tt, ff, ss = CORNERS
        summary["corners"][ss]["pulse"]["min_period_ps"] = 601
        d = dict(name="d", early_ps=600, late_ps=1000, setup_ps=0, hold_ps=0)
        timing = dict(uncertainty_ps=0, corners=[dict(name=c, endpoints=[d]) for c in CORNERS])
        result = windows(timing, summary, 2)
        self.assertTrue(result[tt]["feasible"])
        self.assertEqual(result[ff]["min_period_ps"], 600)
        self.assertEqual(result[ss]["data_floor_ps"], 500)
        self.assertFalse(result[ss]["feasible"])
        self.assertFalse(result["all"]["feasible"])
        summary["corners"][ff]["pulse"]["min_period_ps"] = 0
        with self.assertRaisesRegex(ValueError, "pulse width"):
            windows(timing, summary, 2)
        timing["corners"].pop()
        with self.assertRaisesRegex(ValueError, "corner set"):
            windows(timing, summary, 2)

    def test_more_waves_tighten_the_next_launch_hold(self):
        summary = dict(corners={c: dict(pulse=dict(min_period_ps=200)) for c in CORNERS})
        d = dict(name="d", early_ps=930, late_ps=1230, setup_ps=50, hold_ps=10)
        timing = dict(uncertainty_ps=20, corners=[dict(name=c, endpoints=[d]) for c in CORNERS])
        third = windows(timing, summary, 3)["all"]
        fourth = windows(timing, summary, 4)["all"]
        self.assertEqual((third["min_period_ps"], third["max_period_ps"]), (434, 450))
        self.assertTrue(third["feasible"])
        self.assertEqual((fourth["min_period_ps"], fourth["max_period_ps"]), (325, 300))
        self.assertFalse(fourth["feasible"])
