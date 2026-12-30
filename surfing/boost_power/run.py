"""Substitute extracted low-current cells on coupled dot4_folded wires."""

from argparse import ArgumentParser
from collections import Counter
import json
import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.boost_power import cell, holdout, loads
from surfing.folded_rc import run as folded
from surfing.matched_power.energy import save_current
from surfing.rc_crosscheck import challenge
from surfing.relay_trim import deck
from surfing.routed_pvt import run as pvt
from surfing.routed_tracking import fixture, measure
from surfing.tile.trace import edges, events, read_raw

TESTS = ("standard", "carry", "challenge", "holdout", "early", "late", "ff", "ss")
MODES = ("weak", "drive", "folded", "no_boost", "parity_only")
SETTINGS = {"tt": (680, 2000), "ff": (460, 1250), "ss": (2160, 6070)}


def substitute(d, mode):
    """Keep the source LEF and routed pins as provenance for the inherited wires."""
    if mode == "folded":
        return d
    a = d["annotation"]
    a.update(inherited_wires=True, preview=True, replacement=mode)
    if mode in ("weak", "drive"):
        manifest = HERE / "weak.json"
        alt = json.loads(manifest.read_bytes())
        ref = json.loads((folded.FAMILY / "folded.json").read_bytes())["cells"]
        for name, digest in alt["sha256"].items():
            if folded.digest(HERE / name) != digest:
                raise ValueError(f"Changed library file {name}")
        counts = Counter(g["op"] for g in d["graph"]["nodes"])
        delta = 0
        for name, n in counts.items():
            c = alt["cells"][name]
            if (c["ports"] != ref[name]["ports"] or c["directions"] != ref[name]["directions"]
                    or c["drc_errors"] or c["access_drc_errors"]
                    or not c["mos_graph_match"] or not c["gds_roundtrip_match"]):
                raise ValueError(name)
            delta += n * (ref[name]["area_um2"] - c["area_um2"])
        a.update(replacement_sha256=folded.digest(manifest),
                 projected_cell_area_um2=round(a["cell_area_um2"] - delta, 4))
        lib = (HERE / "weak.spice").read_text()
        if mode == "drive":
            report = HERE / "drive.json"
            drive = json.loads(report.read_bytes())
            for name, digest in drive["sha256"].items():
                if folded.digest(HERE / name) != digest:
                    raise ValueError(f"Changed drive library {name}")
            strong = drive["cells"]["sxor3_drive"]
            if (strong["ports"] != ref["sxor3"]["ports"]
                    or strong["directions"] != ref["sxor3"]["directions"]
                    or strong["drc_errors"] or strong["access_drc_errors"]
                    or not strong["mos_graph_match"] or not strong["gds_roundtrip_match"]):
                raise ValueError("Driver pin convention changed")
            d["deck"], selection = loads.select(d["deck"])
            lib += (HERE / "drive.spice").read_text()
            extra = strong["area_um2"] - alt["cells"]["sxor3"]["area_um2"]
            area = a["projected_cell_area_um2"] + len(selection["selected_ff"]) * extra
            a.update(drive_sha256=folded.digest(report), drive=selection,
                     projected_cell_area_um2=round(area, 4))
    else:
        a["sizing_only"] = True
        lib = cell.preview(mode)
    d["cell_files"]["folded.spice"] = folded.shared(lib)
    return d


def design(test, mode="weak"):
    if test not in TESTS or mode not in MODES:
        raise ValueError((test, mode))
    corner = test if test in ("ff", "ss") else "tt"
    period, read = SETTINGS[corner]
    d = folded.prepare(deck.ROUTE, period, corner, read, stress=test == "carry")
    if test == "challenge":
        d = folded.replace_words(d, challenge.words())
    if test == "holdout":
        d = folded.replace_words(d, holdout.words())
    if test in ("early", "late"):
        d["deck"] = fixture.launch(d["deck"], fixture.SHIFTS[test])
        d["roots"] = ["injection", "pin_xb0_neg0_in"]
    if test == "ff":
        d = pvt.power_up(d)
    return substitute(d, mode)


def run(root, test, mode="weak", measure_only=False):
    d = design(test, mode)
    folder = root / f"{mode}_{test}"
    if not measure_only:
        print("Starting", folder, flush=True)
        folded.stage(d, folder)
        folded.simulate(folder)
    start = pvt.POWER_UP_PS if test == "ff" else None
    r = folded.measure(d, folder, start_ps=start)
    r["fixed_read_ps"] = r.pop("carry_read_ps")
    folded.qualify(r)
    row = folded.summary(r)
    row.update(test=test, mode=mode, energy_pj=r["energy_pj"])
    if test in ("ff", "ss"):
        row["startup"] = pvt.startup(test, d, folder)
    if test == "ff":
        raw = folded.measure(d, folder)
        row["audit_start_ps"] = start
        row["startup"].update(from_power_on_errors=raw["errors"],
                              from_power_on_verdict=raw["verdict"])
    time, volts = read_raw(folder / "trace.raw", d["source"]["stop_ps"])
    time, volts = pvt.window(time, volts, start)
    row["iv_sha256"] = save_current(folder / "supply.iv.gz", time, volts["i(vdd)"])
    if test in ("carry", "challenge", "holdout"):
        pair = ("pin_xrx8_one", "pin_xrx8_zero")
        row["rx8"] = events(pair, {p: edges(time, volts[p], 0.9) for p in pair})
        row["q8"] = edges(time, volts["q8"], 0.9)
    if test in ("early", "late"):
        selected = measure.packed(d, time, volts)
        row["motion"] = {
            "tx": selected["rise_fs"]["drivers"][:len(d["graph"]["inputs"])],
            "rx": selected["rise_fs"]["receivers"],
            "injection": selected["crossings"]["injection"]["rise_ps"],
            "spine": selected["crossings"]["pin_xb0_neg0_in"]["rise_ps"],
            "shift_ps": fixture.SHIFTS[test],
        }
    for name, info in (("results", r), ("summary", row)):
        (folder / f"{name}.json").write_text(json.dumps(info, indent=2, allow_nan=False) + "\n")
    print(test, row["verdict"], row["errors"], row["common_q_bands_ps"],
          row["energy_per_launch_pj"], flush=True)
    return row["verdict"] == "pass"


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("tests", nargs="+", choices=TESTS)
    parser.add_argument("--mode", choices=MODES, default="weak")
    parser.add_argument("--measure-only", action="store_true")
    args = parser.parse_args()
    os.nice(max(0, 15 - os.nice(0)))
    passes = [run(args.root, test, args.mode, args.measure_only) for test in args.tests]
    raise SystemExit(int(not all(passes)))
