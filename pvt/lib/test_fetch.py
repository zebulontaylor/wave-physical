"""Exercise the library pins and NLDM comparison without a local PDK."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import fetch

CELL = b"""    cell ("sky130_fd_sc_hd__inv_1") {
        pin ("Y") {
            timing () {
                related_pin : "A";
                cell_rise ("del_1") {
                    values("1.840000e-05");
                }
            }
        }
    }
"""


class LibraryTest(unittest.TestCase):
    def test_pins(self):
        manifest = json.loads(fetch.MANIFEST.read_bytes())
        self.assertRegex(manifest["commit"], r"^[0-9a-f]{40}$")
        cases = manifest["corners"]
        self.assertEqual(len(cases), 16)
        self.assertEqual(len({r["sha256"] for r in cases.values()}), len(cases))
        self.assertEqual({k for k, v in cases.items() if not v["in_range"]},
                         {"ss_n40C_1v28", "ss_n40C_1v35"})
        for key, row in cases.items():
            proc, temp, volt = key.split("_")
            self.assertIn(proc, ("tt", "ss", "ff"))
            self.assertEqual(row["process"], proc)
            self.assertEqual(row["temperature_c"], int(temp.removesuffix("C").replace("n", "-")))
            self.assertEqual(row["voltage_v"], float(volt.replace("v", ".")))
            self.assertEqual(row["in_range"], 1.40 <= row["voltage_v"] <= 1.95)
            self.assertRegex(row["sha256"], r"^[0-9a-f]{64}$")
            self.assertEqual(row["file"], f"{fetch.PREFIX}{key}.lib")
        anchors = {r["file"]: r["control_sha256"] for r in cases.values() if r["anchor"]}
        routed = fetch.MANIFEST.resolve().parents[3] / "wave-lab/reports/sky130/routed.json"
        for pair in json.loads(routed.read_bytes()):
            for design in ("wave", "pipe"):
                saved = pair[design]["sha256"]
                self.assertEqual(anchors, {k: v for k, v in saved.items() if k.endswith(".lib")})

    def test_inventory_checks_the_operating_point(self):
        name = "tt_025C_1v80"
        manifest = json.loads(fetch.MANIFEST.read_bytes())
        row = manifest["corners"][name]
        manifest.update(cells=1, pins=1, timing_groups=1)
        data = b"""library ("sky130_fd_sc_hd__tt_025C_1v80") {
    revision : 1.0;
    delay_model : "table_lookup";
    time_unit : "1ns";
    voltage_unit : "1V";
    capacitive_load_unit(1.0, "pf");
    default_operating_conditions : "tt_025C_1v80";
    operating_conditions ("tt_025C_1v80") {
        voltage : 1.8;
        temperature : 25;
    }
    voltage_map("VGND", 0.0);
    voltage_map("VPWR", 1.8);
    nom_voltage : 1.8;
    nom_temperature : 25;
""" + CELL + b"}\n"
        self.assertEqual(len(fetch.inventory(data, name, row, manifest)), 3)
        for old, new in [(b"1ns", b"1ps"), (b"pf", b"ff"), (b"25;", b"100;"),
                         (b"1.8);", b"1.6);"), (b"timing ()", b"ccsn_first_stage ()"),
                         (b"timing ()", b"internal_power ()")]:
            with self.subTest(change=new), self.assertRaises(ValueError):
                fetch.inventory(data.replace(old, new), name, row, manifest)

    def test_decimal_and_noise(self):
        noise = b"""                ccsn_first_stage () {
                    is_inverting : true;
                }
"""
        control = CELL.replace(b'                related_pin', noise + b'                related_pin')
        fetch.compare("ff", CELL.replace(b"1.840000e-05", b"0.0000184"), control)
        for old, new in [(b"1.840000e-05", b"0.0000185"), (b'"A"', b'"B"')]:
            with self.assertRaisesRegex(ValueError, "different pin or timing"):
                fetch.compare("ff", CELL.replace(old, new), control)

    def test_bad_download_never_enters_cache(self):
        def partial(cmd, **kwargs):
            Path(cmd[cmd.index("-o") + 1]).write_bytes(b"partial download")

        with TemporaryDirectory() as tmp, patch("fetch.subprocess.run", side_effect=partial):
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                fetch.provision(Path(tmp))
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_offline_check_refuses_stale_file(self):
        with TemporaryDirectory() as tmp, patch("fetch.subprocess.run") as curl:
            path = Path(tmp) / fetch.MANIFEST.name
            path.write_bytes(fetch.MANIFEST.read_bytes())
            first = next(iter(json.loads(path.read_bytes())["corners"].values()))
            stale = path.parent / first["file"]
            stale.write_bytes(CELL)
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                fetch.provision(path.parent, check=True)
            curl.assert_not_called()
            self.assertEqual(stale.read_bytes(), CELL)


if __name__ == "__main__":
    unittest.main()
