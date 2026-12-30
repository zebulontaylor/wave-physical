"""Verify the saved physical views without downloading the process files."""

from collections import defaultdict
from decimal import Decimal
import json
import unittest

import build
from cells import HEIGHT
from compare import HERE, combine_parallel, flatten, match, read, reference
from deck import remap, shared


def inspect(text, alias):
    """Recover every device and the sum of explicit capacitors incident on each net."""
    deck = read(text)
    pins, defaults, body = deck[alias]
    if defaults or len({tokens[0] for tokens, _ in body}) != len(body):
        raise ValueError(f"Duplicate element or parameters in {alias}")
    devices, caps = [], defaultdict(Decimal)
    for tok, params in body:
        if tok[0].startswith("x"):
            if set(params) != {"w", "l", "ad", "as", "pd", "ps"} or min(map(Decimal, params.values())) <= 0:
                raise ValueError(f"Invalid geometry {tok}")
            devices.append((tok, params))
        else:
            _, a, b, value = tok
            if a == b or not value.endswith("f") or Decimal(value[:-1]) <= 0:
                raise ValueError(f"Invalid capacitance {tok}")
            caps[a] += Decimal(value[:-1])
            caps[b] += Decimal(value[:-1])
    deck[alias] = pins, {}, devices
    return pins, list(flatten(deck, alias)), {k: float(v) for k, v in caps.items()}


class Views(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.library = build.cells()
        cls.report = json.loads((HERE/"results.json").read_text())

    def test_inputs_and_views(self):
        self.assertEqual(self.report["sources_sha256"], {
            str(p.relative_to(HERE.parent)): build.digest(p) for p in build.SOURCES})
        self.assertEqual(self.report["views_sha256"], {
            name: build.digest(HERE/name) for name in (*build.LIBRARIES, *build.ABSTRACTS, *build.TRACK_VIEWS)})
        for name, entries in build.ABSTRACTS.items():
            self.assertEqual((HERE/name).read_text(), build.lef(self.library[k] for k in entries))
        self.assertEqual(self.report["abutment"]["items"], 0)
        self.assertEqual(self.report["abutment"]["instances"], 4*len(self.library))

    def test_access_windows(self):
        self.assertEqual((HERE/"tracks.lef").read_text(), build.lef(map(build.routed, build.GATES)))
        for name in build.TRACKS:
            c = build.routed(name)
            for pin, (x, y) in c.pins.items():
                if pin not in ("fast", "yt", "yf"):
                    self.assertEqual(y % 680, 340)
                    self.assertTrue(any(layer == "m2" and l <= x-140 and r >= x+140 and
                                        b <= y-185 and t >= y+185
                                        for layer, l, b, r, t in c.rects))
            pins, devices, caps = inspect((HERE/"tracks.spice").read_text(), name)
            self.assertEqual(caps, self.report["track_variants"][name]["incident_wire_ff"])
            self.assertEqual((pins, devices), inspect((HERE/"rails.spice").read_text(), name)[:2])

    def test_geometry(self):
        rows = self.report["cells"]
        self.assertEqual(set(self.library), set(rows))
        for name, c in self.library.items():
            with self.subTest(name=name):
                row = rows[name]
                self.assertEqual(c.width % 460, 0)
                self.assertEqual(c.width/1000, row["width_um"])
                self.assertEqual(row["height_um"], 5.44)
                self.assertEqual(row["area_um2"], c.width*HEIGHT/1e6)
                self.assertIs(row["mos_graph_match"], True)
                self.assertIs(row["gds_roundtrip_match"], True)
                self.assertEqual(row["drc_errors"], 0)
                self.assertEqual(row["pin_centres_nm"], {k: list(v) for k, v in c.pins.items()})
                for x, y in c.pins.values():
                    self.assertEqual(x % 460, 230)
                    self.assertIn(("m2", x-140, y-190, x+140, y+190), c.rects)
                for _, l, b, r, t in c.rects:
                    self.assertTrue(0 <= l < r <= c.width and -170 <= b < t <= HEIGHT+170)

    def test_every_extracted_mos_and_cap(self):
        for file, names in build.LIBRARIES.items():
            text = (HERE/file).read_text()
            self.assertEqual(set(read(text)), {build.model(k)[2] for k in names})
            for name in names:
                with self.subTest(name=name):
                    row = self.report["cells"][name]
                    model, overrides, alias = build.model(name)
                    expected_pins, expected = reference(name, model, overrides)
                    pins, devices, caps = inspect(text, alias)
                    self.assertEqual(pins, expected_pins)
                    self.assertEqual(len(devices), row["drawn_fets"])
                    self.assertEqual(set(pins) | {"vss"}, set(self.library[name].labels))
                    self.assertCountEqual(combine_parallel(expected), combine_parallel(devices))
                    self.assertEqual(caps, row["incident_wire_ff"])
                    self.assertEqual(set(caps), {n for *_, nodes in expected for n in nodes})

    def test_pin_short_and_body_error(self):
        pins, devices, _ = inspect((HERE/"rails.spice").read_text(), "sxor")
        fixed = {k: k for k in pins+["0"]}
        swapped = [(m, l, w, (s, g, d, b)) for m, l, w, (d, g, s, b) in devices]
        self.assertTrue(match(devices, swapped, fixed))
        short = [(m, l, w, tuple("at" if n == "af" else n for n in nets))
                 for m, l, w, nets in devices]
        with self.assertRaises(ValueError):
            match(devices, short, fixed)
        m, l, w, (d, g, s, b) = swapped[0]
        swapped[0] = m, l, w, (d, g, s, "0" if b == "vdd" else "vdd")
        with self.assertRaises(ValueError):
            match(devices, swapped, fixed)

    def test_size_selection(self):
        text = "X1 a b vdd inv wn=0.950\nX2 a b y vdd surf_tap wn=2.4\n"
        self.assertEqual(remap(text), "X1 a b vdd inv_095\nX2 a b y vdd surf_tap_240\n")
        with self.assertRaises(ValueError):
            remap(text.replace("2.4", "3.0"))
        for file in build.LIBRARIES:
            spice = (HERE/file).read_text()
            converted = shared(spice)
            self.assertEqual(converted.count("01v8__model"), spice.count(" sky130_fd_pr__"))
            self.assertNotIn("\nX", converted)


class Resistance(unittest.TestCase):
    def test_distributed_model(self):
        from resistance import contract
        report = json.loads((HERE/"resistance.json").read_text())
        rc = HERE/"resistance.spice"
        for key, digest in report["sha256"].items():
            path = {"sxor.spice": rc, "models.sha256": HERE.parent/key}.get(key, HERE/key)
            self.assertEqual(build.digest(path), digest)
        shorted, stats = contract(rc.read_text())
        self.assertEqual(stats, {"signal_nets": 19, "drawn_fets": 30, "resistors": 86})
        for key, value in stats.items():
            self.assertEqual(report[key], value)
        self.assertNotIn("\nR", shorted)
        for mode in ("shorted", "lumped", "distributed"):
            self.assertEqual(set(report[mode]), {"01_off", "01_assisted", "11_off", "11_assisted"})
            for values in report[mode].values():
                self.assertGreater(values["active_peak_v"], 1.62)
                self.assertLess(values["idle_peak_v"], .9)
                self.assertGreater(values["delay_ps"], 0)


class Tuning(unittest.TestCase):
    def test_timing_chain_inverters_use_one_master(self):
        from drive import drive
        from taper import tapered
        from weak import weak
        master = build.lef([build.static("inv")])
        for c in (weak(500), weak(550), build.static("inv_070"),
                  build.static("inv_080"), tapered(), drive()):
            with self.subTest(name=c.name):
                self.assertEqual(build.lef([c]).replace(c.name, "inv"), master)

    def test_weak_inverters_fit_routed_master(self):
        from weak import weak
        report = json.loads((HERE/"weak.json").read_text())
        route = json.loads((HERE.parent/"wires/full_raised.json").read_text())
        for filename, expected_hash in report["sha256"].items():
            self.assertEqual(build.digest(HERE/filename), expected_hash)
        self.assertEqual(report["sha256"]["support.lef"], route["support_sha256"])
        cells = [weak(wn) for wn in (550, 500)]
        self.assertEqual((HERE/"weak.lef").read_text(), build.lef(cells))
        deck = (HERE/"weak.spice").read_text()
        self.assertEqual(set(read(deck)), {"inv_055", "inv_050"})
        for c, width in zip(cells, ("0.55", "0.50")):
            row = report["cells"][c.name]
            self.assertEqual(c.width, route["widths"]["inv"]*460)
            self.assertEqual(row["area_um2"], c.width*HEIGHT/1e6)
            self.assertEqual(row["pin_centres_nm"], {k: list(v) for k, v in c.pins.items()})
            self.assertEqual(row["drc_errors"], 0)
            self.assertTrue(row["gds_roundtrip_match"] and row["mos_graph_match"])
            expected_pins, expected = reference("inv", "inv", {"wn": Decimal(width)})
            pins, devices, caps = inspect(deck, c.name)
            self.assertEqual(pins, expected_pins)
            self.assertEqual(caps, row["incident_wire_ff"])
            self.assertEqual((len(devices), row["drawn_fets"]), (2, 2))
            self.assertCountEqual(combine_parallel(expected), combine_parallel(devices))

    def test_extra_cells(self):
        from drive import drive
        from relay import relay
        from taper import tapered
        for stem, cell, n in (("taper", tapered(), 2), ("drive", drive(), 2),
                                ("relay", relay(), 14)):
            report = json.loads((HERE/f"{stem}.json").read_text())
            for filename, expected_hash in report["sha256"].items():
                self.assertEqual(build.digest(HERE/filename), expected_hash)
            if stem == "relay":
                source = HERE.parent/"pseudo/relay.spice"
                self.assertEqual(build.digest(source), report["source_sha256"])
                refs = read((HERE.parent/"and.spice").read_text()+"\n"+source.read_text())
                expected = list(flatten(refs, "psbuf"))
            else:
                width = "1.30" if stem == "drive" else "1.15"
                _, expected = reference("inv", "inv", {"wn": Decimal(width)})
            self.assertEqual((HERE/f"{stem}.lef").read_text(), build.lef([cell]))
            row = report["cells"][cell.name]
            self.assertEqual(row["drc_errors"], 0)
            self.assertEqual(row["area_um2"], cell.width*HEIGHT/1e6)
            _, devices, caps = inspect((HERE/f"{stem}.spice").read_text(), cell.name)
            self.assertEqual(caps, row["incident_wire_ff"])
            self.assertEqual((len(devices), row["drawn_fets"]), (n, n))
            self.assertCountEqual(combine_parallel(expected), combine_parallel(devices))


class SupplyClearance(unittest.TestCase):
    def test_all_raised_contacts(self):
        from raised import raised, access
        report = json.loads((HERE/"raised.json").read_text())
        for filename, expected in report["sha256"].items():
            self.assertEqual(build.digest(HERE/filename), expected)
        self.assertEqual((HERE/"raised.lef").read_text(), build.lef(map(raised, build.GATES)))
        for name in build.GATES:
            c = raised(name)
            row = report["cells"][name]
            self.assertEqual(row["access_drc_errors"], 0)
            self.assertEqual(row["drc_errors"], 0)
            self.assertEqual(row["area_um2"], build.surfing(name).width*HEIGHT/1e6)
            self.assertEqual(row["min_met2_edge_nm"], 350)
            for layer, _, b, _, t in c.rects:
                if layer == "m2":
                    self.assertGreaterEqual(min(b, HEIGHT-t), 325)
                if layer == "m1" and b > 0 and t < HEIGHT:
                    self.assertGreaterEqual(min(b, HEIGHT-t), 380)
            fixture = access(name)
            for x, y in c.pins.values():
                self.assertIn(("v2", x-140, y-140, x+140, y+140), fixture.rects)
            if name != "surf":
                pins, devices, caps = inspect((HERE/"raised.spice").read_text(), name)
                self.assertEqual(caps, row["incident_wire_ff"])
                old_pins, old_devices, _ = inspect((HERE/"rails.spice").read_text(), name)
                self.assertEqual(pins, old_pins)
                self.assertCountEqual(devices, old_devices)
