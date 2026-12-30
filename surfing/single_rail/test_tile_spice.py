"""Check the shared tile deck and its probe list without running ngspice."""

import unittest

from surfing.single_rail import map as mapping
from surfing.single_rail import spice, tile_check, tile_fit, tile_map, tile_spice


class TileSpiceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.design = tile_map.assemble(tile_map.lean_dot())
        cls.schedule = tile_fit.initial()
        cls.words = [0, 0xffffffffffffffff, 0x0123456789abcdef]

    def deck(self, design=None):
        # Exercise the mapped cells and pin inventory independently of a local
        # PDK cache. The coupled SPEF parser has its own fixture in test_spice.
        design = design or self.design
        external = design["inputs"] + design["outputs"] + design["phases"] + design["evaluates"]
        names = {port: port for port in external}
        ports = {}
        for cell in design["cells"]:
            kind, name = cell["type"], cell["name"]
            supplies = ["vdd"] if kind == mapping.RELAY else list(spice.POWER)
            ports[kind] = [*cell["pins"], *supplies]
            for pin in cell["pins"]:
                names[f"{name}:{pin}"] = f"pin_{name}_{pin.lower()}"
        expected = [mapping.evaluate(design, word) for word in self.words]
        return spice.deck(design, self.schedule, self.words, ports, names, [], expected,
                          "tt", 5, threads=4)

    def test_shared_sources_and_probes(self):
        text, meta = self.deck()
        lines = text.splitlines()
        sources = [line.split()[1] for line in lines if line.startswith("V")]
        self.assertCountEqual(sources, ["vdd", *tile_map.INPUTS, "phase0", "phase1", "eval0", "eval1"])
        self.assertIn("set num_threads=4", lines)
        self.assertIn(f"tran 5p {meta['stop_ps']}p 0 5p", lines)
        self.assertEqual(sum(line.endswith(" pulse_relay") for line in lines), 104)
        self.assertEqual([line for line in lines if line.startswith("Cout")],
                         [f"Cout{i} sums{i} 0 6f" for i in range(40)])
        saved = [name[2:-1] if name.startswith("v(") else name
                 for line in lines if line.startswith(".save") for name in line.split()[1:]]
        self.assertCountEqual(saved, tile_check.inventory(meta))
        self.assertEqual(len(saved), 4 + 104 * 4 + 40 + 1)

    def test_split_carry_deck_uses_the_routed_relay_counts(self):
        dot = tile_map.load_dot(tile_map.ARCHIVE.with_name("carry5.tar.xz"))
        text, meta = self.deck(tile_map.assemble(dot))
        self.assertEqual([len(stage["pulses"]) for stage in meta["stages"]], [60, 40])
        self.assertEqual(len(tile_check.inventory(meta)), 4 + 100 * 4 + 40 + 1)
        self.assertEqual(sum(line.endswith(" pulse_relay") for line in text.splitlines()), 100)
        meta["interconnect"] = dict(coupling_ff=20)
        summary = dict(coupling_ff=20, cell_counts=dict(pulse_relay=100))
        tile_spice.validate_deck(meta, summary)
        # Even a symmetric omission must fail against the route inventory.
        pulses = meta["stages"][0]["pulses"]
        pulses[:] = [pulse for pulse in pulses if not pulse["name"].endswith("_236")]
        with self.assertRaisesRegex(ValueError, "relay count"):
            tile_spice.validate_deck(meta, summary)

    def test_reject_inconsistent_expected_bits_and_coupling(self):
        _, meta = self.deck()
        meta["interconnect"] = dict(coupling_ff=20)
        summary = dict(coupling_ff=20, cell_counts=dict(pulse_relay=104))
        tile_spice.validate_deck(meta, summary)
        with self.assertRaisesRegex(ValueError, "coupling"):
            tile_spice.validate_deck(meta, dict(summary, coupling_ff=0))
        meta["outputs"]["sums39"][1] ^= 1
        with self.assertRaisesRegex(ValueError, "launch 1"):
            tile_spice.validate_deck(meta, summary)

    def test_reject_invalid_operands_and_sampling(self):
        for words in ([], [-1], [1 << 64], [1.5]):
            with self.assertRaisesRegex(ValueError, "64-bit"):
                tile_spice.prepare("unused", self.schedule, "unused", words)
        with self.assertRaisesRegex(ValueError, "maximum step"):
            tile_spice.prepare("unused", self.schedule, "unused", self.words, step_ps=10)
        with self.assertRaisesRegex(ValueError, "guard"):
            tile_spice.prepare("unused", dict(self.schedule, guard_ps=29), "unused", self.words)
