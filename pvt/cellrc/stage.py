"""Measure isolated HD stages at exact Liberty slew and load grid points."""

import csv
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from pvt.analog import monitor
from pvt.cellrc.extract import BUILD, HERE, VIEWS as FILES, LAYOUT
from pvt.lib import fetch
from surfing.reference import hd
from surfing.tile import run, trace

CORNERS = ("tt_025C_1v80", "ff_n40C_1v95", "ss_n40C_1v40", "ss_n40C_1v60")
CELLS = ("dlygate4sd3_1", "inv_1")
VIEWS = ("schematic", "junctions", "extracted")
INDICES = (1, 2, 3)
STEP = 2


def table(body, kind):
    block, = re.findall(rf"\b{kind} \([^)]*\) \{{(.*?)\}}", body, re.S)
    slew, load, *rows = [[round(float(v)*1000, 6) for v in line.split(",")]
                         for line in re.findall(r'"([^"]+)"', block)]
    if len(rows) != len(slew) or any(len(r) != len(load) for r in rows):
        raise ValueError(f"invalid {kind} table")
    return {i: (slew[i], load[i], rows[i][i]) for i in INDICES}


def points(corner, library):
    text = fetch.verified(fetch.OUT / library["file"], library["sha256"]).decode()
    header = text.split("    cell (")[0]
    thresholds = dict(re.findall(r"\b(\w+_threshold_pct_\w+)\s*:\s*([.0-9]+)", header))
    for tag, expected in (("input", 50), ("output", 50), ("slew_lower", 20), ("slew_upper", 80)):
        for edge in ("rise", "fall"):
            if float(thresholds[f"{tag}_threshold_pct_{edge}"]) != expected:
                raise ValueError(f"unexpected {tag} threshold at {corner}")
    for cell in CELLS:
        body = text.split(f'    cell ("{hd.PREFIX}{cell}")')[1].split("    cell (")[0]
        for edge in ("rise", "fall"):
            delays = table(body, "cell_" + edge)
            slews = table(body, edge + "_transition")
            for key, (slew, load, delay) in delays.items():
                if slews[key][:2] != (slew, load):
                    raise ValueError(f"timing and transition indices differ at {corner}/{cell}")
                yield dict(corner=corner, cell=cell, index=key, output=edge,
                           input_ps=slew, load_ff=load, lib_delay_ps=delay, lib_slew_ps=slews[key][2])


def deck(library, rows, stop):
    supply = library["voltage_v"]
    lines = ["HD cell timing", ".option scale=1u klu", f'.temp {library["temperature_c"]}',
             ".param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0",
             '.include "models.spice"', '.include "hd.spice"', f"Vdd vdd 0 {supply}"]
    cells = (HERE / "monitor.spice").read_text()
    for cell in CELLS:
        raw, = re.findall(rf"^\.subckt {cell} .*?^\.ends$", cells, re.M | re.S)
        bare = "\n".join(r for r in raw.splitlines() if not r.startswith("C"))
        lines.extend([bare.replace(cell, cell+"_junctions"), raw.replace(cell, cell+"_extracted")])
    for row in rows:
        if row["output"] == "fall":
            continue
        cell, idx = row["cell"], row["index"]
        waveform = f"a_{cell}_{idx}"
        ramp = row["input_ps"] / .6
        lines.extend([f"V{waveform} {waveform} 0 PULSE(0 {supply} 100p {ramp}p {ramp}p "
                      f"{stop/2-ramp}p {stop}p)", f".save v({waveform})"])
        for view in VIEWS:
            kind = cell if view == "schematic" else cell+"_"+view
            out = f"y_{cell}_{idx}_{view}"
            lines.extend([f"X{out} {waveform} 0 0 vdd vdd {out} {kind}",
                          f'C{out} {out} 0 {row["load_ff"]}f', f".save v({out})"])
    lines.extend([".control", "set num_threads=1", f"tran {STEP}p {stop}p 0 {STEP}p",
                  "write trace.raw all", "quit", ".endc", ".end", ""])
    return "\n".join(lines)


def measure(raw, stop, supply, rows):
    t, v = trace.read_raw(raw, stop)

    def crossing(pin, edge, fraction):
        stamp, = trace.edges(t, v[pin], supply*fraction)[edge + "_ps"]
        return stamp

    def slew(pin, edge):
        return abs(crossing(pin, edge, .8) - crossing(pin, edge, .2))

    for row in rows:
        cell, idx, edge = row["cell"], row["index"], row["output"]
        source_edge = ({"rise": "fall", "fall": "rise"}[edge] if cell == "inv_1" else edge)
        source = f"a_{cell}_{idx}"
        if abs(slew(source, source_edge) - row["input_ps"]) > .002:
            raise ValueError("ramp differs from Liberty input slew")
        start = crossing(source, source_edge, .5)
        for view in VIEWS:
            out = f"y_{cell}_{idx}_{view}"
            row[view+"_delay_ps"] = round(crossing(out, edge, .5) - start, 3)
            row[view+"_slew_ps"] = round(slew(out, edge), 3)


def simulate(folder):
    libraries = json.loads(fetch.MANIFEST.read_text())["corners"]
    results, hashes = [], {}
    for corner in CORNERS:
        library = libraries[corner]
        rows = list(points(corner, library))
        dest = folder / corner
        monitor.stage(dest, library["process"])
        stop = 9000 if library["process"] == "ss" else 3600
        source = deck(library, rows, stop)
        (dest / "run.sp").write_text(source)
        run.simulate(dest)
        measure(dest / "trace.raw", stop, library["voltage_v"], rows)
        hashes[corner] = dict(lib_sha256=library["sha256"], deck_sha256=hd.digest(dest/"run.sp"),
                              trace_sha256=trace.payload_sha256(dest/"trace.raw"))
        results.extend(rows)
        print(corner, rows[1], flush=True)
    with (folder / "stages.csv").open("w") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(results[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(results)
    report = dict(**inputs(), results_sha256=hd.digest(folder/"stages.csv"), corners=hashes)
    (folder / "stages.json").write_text(json.dumps(report, indent=2)+"\n")


def inputs():
    setup = json.loads(LAYOUT.read_text())
    return dict(max_step_ps=STEP, hd_revision=hd.REV, primitive_revision=hd.sweep.REV,
                magic=setup["magic"], sky130A_sha256=setup["sky130A_sha256"],
                views_sha256={view: hd.digest(HERE/view) for view in FILES})


if __name__ == "__main__":
    simulate(BUILD / "stages")
