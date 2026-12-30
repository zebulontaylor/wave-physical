"""Make an isolated K-cycle test from a compact tile's checked propagation SDF."""

import argparse
from pathlib import Path
import re
from shutil import copyfile

from preflight import HERE, ROOT, directory, read, require
from gate import trial
from phase import aperture, shifted
from gate.check import gate_cases
from screen import digest, dump


def stages(info, layout, mapping):
    """The stage number is the first edge at which the midpoint must hold word zero."""
    names = info["middles"]
    if info["top"] == "tiledcompact_wave":
        require(not names, "wave has intermediate state")
        return layout.get("wave_cycles", 2), [64, 40], []
    require(info["top"] == "tiledcompact_pipe" and names, "expected a compact registered tile")
    k = mapping.get("pipeline_cycles", 2)
    widths = mapping.get("stage_widths", [64, len(names), 40])
    require(k == layout.get("pipeline_cycles", 2) and len(widths) == k + 1
            and widths[0] == 64 and widths[-1] == 40 and min(widths) > 0
            and sum(widths[1:-1]) == len(names), "incorrect registered stage widths")
    if k == 2 and "stage_widths" not in mapping:
        return k, widths, [1] * len(names)
    expected = {f"m{i}_{bit}": i for i in range(1, k) for bit in range(widths[i])}
    require(set(names) == expected.keys(), "routed midpoint banks differ from cut map")
    return k, widths, [expected[n] for n in names]


def middle(info, timing):
    names = info["middles"]
    if not names:
        return ""
    source = (HERE / "middle.sv.in").read_text()
    limits = []
    for index, corner in enumerate(timing["corners"]):
        tag = corner["name"][:2].upper()
        limits.append(("`ifdef" if index == 0 else "`elsif") + " CORNER_" + tag)
        rows = {row["name"]: row for row in corner["endpoints"]}
        for j, name in enumerate(names):
            for edge in ("rise", "fall"):
                row = rows[f"{name}/D:{edge}"]
                for side in ("setup", "hold"):
                    value = 1000 * max(0, row[side + "_ps"] + timing["uncertainty_ps"])
                    limits.append(f"        {side}_{edge}[{j}] = {value};")
    limits.append("`endif")
    source = source.replace("@COUNT@", str(len(names))).replace("@LIMITS@", "\n".join(limits))
    for pin in ("CLK", "D", "Q"):
        terms = ", ".join(f"dut.{name}.{pin}" for name in reversed(names))
        source = source.replace("@" + pin + "@", "{" + terms + "}")
    ids = info["depth"]["middle_stages"]
    return source.replace("@STAGES@", "\n".join(f"        stage[{j}] = {i};" for j, i in enumerate(ids)))


def bench(name, info, timing, folder=None):
    """Keep the original two-cycle and elastic benchmarks byte-for-byte reproducible."""
    setup = trial.SETUP.replace("(latency != 1 && latency != 2)", "(latency < 1 || latency > 16)")
    finish = '        wait (&mid_done);' if info["middles"] else ""
    source = trial.bench(name, info, setup=setup, finish=finish)
    if "high_ps" in info["depth"]:
        high = info["depth"]["high_ps"]
        source = source.replace("#(period_ps / 2.0);\n        end\n    end",
                                f"if (clk) #{high}; else #(period_ps - {high});\n        end\n    end")
        require(f"if (clk) #{high};" in source, "unexpected source clock template")
    if "directed" in info["depth"]:
        values = info["depth"]["directed"]
        before = "for (int i = 0; i < Words; i++) answers[i] = reference(stream[i]);"
        require(source.count(before) == 1, "unexpected arithmetic template")
        prefix = "".join(f"stream[{16+i}] = 64'h{value};\n        " for i, value in enumerate(values))
        source = source.replace(before, prefix + before)
    if info["depth"].get("drive_launch"):
        require(source.count("@(posedge capture_clk[0]);") == 1, "ambiguous drive clock")
        source = source.replace("@(posedge capture_clk[0]);", "@(posedge launch_clk[0]);")
    edits = [
        ("Words + 10", "Words + latency + 10"),
        ("if (i >= 2 && i < Words)", "if (i - latency + 1 < Words)"),
        ("wrong_index[j][i] = result[j] !== answers[i-(3-latency)][j];",
         "wrong_index[j][i-latency] = result[j] !== answers[i-latency+1][j];"),
        ("    for (genvar j = 0; j < N; j++) begin : launches",
         (HERE / "fill.sv.in").read_text() + middle(info, timing) +
         "    for (genvar j = 0; j < N; j++) begin : launches"),
    ]
    for old, new in edits:
        require(source.count(old) == 1, f"unexpected gate bench template at {old}")
        source = source.replace(old, new)
    if info["depth"].get("power"):
        from power.pareto.activity import instrument
        require(folder is not None, "power monitors require the routed netlist")
        cells = trial.inventory((folder / "routed.v").read_text())
        source = instrument(source, cells, info)
    if info["depth"].get("probes"):
        cells = trial.inventory((folder / "routed.v").read_text())
        source = trial.probe(source, cells, info["depth"]["probes"])
    return source


def identity(source):
    info = read(source / "manifest.json")
    route = ROOT / info["route"]
    layout = read(route / "trial.json")
    map_path = route.parents[1] / info["top"] / "tile_map.json"
    sha = layout["sha256"]
    require(layout["top"] == info["top"] and info["source_sha256"].items() <= sha.items()
            and digest(map_path) == sha["tile_map.json"]
            and digest(route / "routed.v") == sha["routed.v"]
            and digest(route / "routed.spef") == sha["routed.spef"], "stale route or stage map")
    _, interface = trial.checked_interface(source, info)
    require(all(info[key] == value for key, value in interface.items()), "unexpected interface or vectors")
    require(layout["bits"] == [64, 40, len(info["middles"])], "unexpected trial register counts")
    k, widths, ids = stages(info, layout, read(map_path))
    require(1 <= k <= 16, "unsupported depth")
    info["depth"] = dict(trial=route.parents[1].name, trial_sha256=digest(route / "trial.json"),
                         area_um2=layout["area_um2"], nominal=k, stage_widths=widths,
                         middle_stages=ids, phase_ps=0, windows=layout["windows"])
    return info


def generate(source_name, name, specs, expect, power=False, probes=(), phase_ps=0, drive_launch=False,
             high_ps=None, prefix=None, midpoint_phase=False):
    source, out = directory(source_name), directory(name)
    info = identity(source)
    k = info["depth"]["nominal"] if expect is None else expect
    cases = []
    for spec in specs:
        tag, period = spec.split(":")
        require(tag in ("tt", "ff", "ss") and 2 <= int(period) < 100000, "invalid corner or period")
        cases.append([tag, int(period), k])
    require(1 <= k <= 16 and len(set(specs)) == len(specs), "invalid capture depth or duplicate case")
    if phase_ps:
        require(all(abs(phase_ps) < period for _, period, _ in cases), "offset must be below a period")
        if midpoint_phase:
            info["depth"]["phase_bank"] = "middle"
        info["depth"].update(phase_ps=phase_ps, synthetic_source=source_name, base_sdf_sha256={})
    if drive_launch:
        info["depth"]["drive_launch"] = True
    if high_ps is not None:
        require(len(cases) == 1 and 0 < high_ps < cases[0][1], "invalid high time")
        info["depth"]["high_ps"] = high_ps
    if prefix is not None:
        words = prefix.read_text().splitlines()
        require(1 <= len(words) <= info["words"]-16 and all(re.fullmatch(r"[0-9a-f]{16}", w) for w in words),
                "expected one 64-bit hex word per line")
        info["depth"].update(directed=words, directed_sha256=digest(prefix))
    if power:
        require(len(cases) == 1 and k <= 4 and k == info["depth"]["nominal"],
                "collect power at a single routed depth from 1 to 4")
        info["depth"]["power"] = True
    if probes:
        info["depth"]["probes"] = list(probes)
    out.mkdir()
    dump(out / "cases.json", cases)
    gate_cases(out / "cases.json", max_latency=16)
    timing = read(source / "timing.json")
    info["sha256"] = {f: info["sha256"][f] for f in ("cells.v", "routed.v", "timing.json")}
    for file, sha in info["sha256"].items():
        require(digest(source / file) == sha, f"changed {file}")
        copyfile(source / file, out / file)
    info["depth"]["launch"] = {}
    for tag, period, _ in cases:
        require(tag in info["annotation"], f"unsupported SDF corner {tag}")
        target = out / (tag + ".sdf")
        if not target.exists():
            raw = source / target.name
            if phase_ps:
                info["depth"]["base_sdf_sha256"][tag] = digest(raw)
                target.write_text(shifted(raw.read_text(), info, phase_ps))
                info["annotation"][tag]["sdf_sha256"] = digest(target)
            else:
                copyfile(raw, target)
        report = aperture(source, tag, period, info, target.read_text())
        info["depth"]["launch"][f"{tag}_{period}"] = report
    (out / "gate_tb.sv").write_text(bench(name, info, timing, out))
    info["sha256"]["gate_tb.sv"] = digest(out / "gate_tb.sv")
    dump(out / "manifest.json", info)
    print(f"{out}: K={k}, widths={info['depth']['stage_widths']}, cases={cases}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", help="existing gate export under build/gate")
    parser.add_argument("name", help="new regression directory under build/gate")
    parser.add_argument("cases", nargs="+", help="corner:period_ps")
    parser.add_argument("--expect", type=int, help="override routed capture depth for a control")
    parser.add_argument("--power", action="store_true", help="add per-pin switching counters")
    parser.add_argument("--probe", action="append", default=[], help="trace a routed instance/pin")
    parser.add_argument("--phase-ps", type=int, default=0, help="synthetic capture-minus-launch offset")
    parser.add_argument("--drive-launch", action="store_true", help="drive half a cycle after launch CLK[0]")
    parser.add_argument("--high-ps", type=int, help="source high time, data drive remains at half a cycle")
    parser.add_argument("--prefix", type=Path, help="64-bit hex words replacing stimulus from word 16")
    args = parser.parse_args()
    try:
        generate(args.source, args.name, args.cases, args.expect, args.power, args.probe,
                 args.phase_ps, args.drive_launch, args.high_ps, args.prefix)
    except (OSError, KeyError, ValueError) as ex:
        parser.error(str(ex))
