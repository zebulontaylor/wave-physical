"""Synthesize, prove, route, and abstract the ws4_dot_macro hard macro.

Includes a 4-stage inv_2 output capture alignment chain (~200 ps, ~50 ps/stage,
zero pulse attenuation) between p30_l1_*/X and dq_*/D so l1/X sees ~2-3 fF load
and DOT_CYCLES=3 capture aligns cleanly near P30's 1.22 ns peak surfing rate.
"""

import argparse
from collections import Counter
import copy
import fcntl
import json
import os
from pathlib import Path
import re
import shutil

from gate import models
from surfing.single_rail import map as mapper, pulse_schedule
from ws4.build import LIB, RELAY_LEF, ROOT, RTL, p30_design_two_bank, prove_region, run

HERE = Path(__file__).resolve().parent


def p30_design_with_obuf(inv_stages=4):
    """Return the proved 2-bank P30 design plus an even inv_2 alignment chain on each output."""
    if inv_stages < 0 or inv_stages % 2 != 0:
        raise ValueError(f"inv_stages must be a non-negative even integer, got {inv_stages}")
    d = copy.deepcopy(p30_design_two_bank())
    if inv_stages == 0:
        return d
    new_outputs = []
    for bit, net in enumerate(d["outputs"]):
        cur = net
        for s in range(inv_stages):
            nxt = f"obuf_{bit}_{s}"
            d["cells"].append(dict(
                name=f"ob_{bit}_{s}",
                type="inv_2",
                stage=2,
                pins=dict(A=cur, Y=nxt),
            ))
            cur = nxt
        new_outputs.append(cur)
    d["outputs"] = new_outputs
    return d


def emit_macro_region(inv_stages=4):
    """Emit proved 2-bank P30 + inv_2 output alignment ws4_region Verilog."""
    d = p30_design_with_obuf(inv_stages)
    lines = ["module ws4_region(input [15:0] a, w, output [9:0] dot, input fast0, eval0, fast1, eval1);"]
    for i in range(16):
        lines.append(f"  wire a{i}; assign a{i} = a[{i}];")
        lines.append(f"  wire b{i}; assign b{i} = w[{i}];")
    declared = {f"a{i}" for i in range(16)} | {f"b{i}" for i in range(16)} | {"fast0", "eval0", "fast1", "eval1"}
    kinds = set()
    for cell in d["cells"]:
        name, kind, pins = cell["name"], cell["type"], cell["pins"]
        out_pin = mapper.output_pin(kind)
        out_net = pins[out_pin]
        if out_net not in declared:
            lines.append(f"  wire {out_net};")
            declared.add(out_net)
        full_kind = kind if kind == mapper.RELAY else mapper.PREFIX + kind
        if kind != mapper.RELAY:
            kinds.add(full_kind)
        args = ", ".join(f".{k}({v.replace('phase', 'fast')})" for k, v in pins.items())
        lines.append(f"  {full_kind} {name} ({args});")
    for i, net in enumerate(d["outputs"]):
        lines.append(f"  assign dot[{i}] = {net};")
    lines.append("endmodule\n")
    return "\n".join(lines), kinds, d


def synth_macro(folder, lib, inv_stages=4):
    if folder.exists():
        raise FileExistsError(f"choose a new build to preserve {folder}")
    folder.mkdir(parents=True)
    circuit, _, d = emit_macro_region(inv_stages)
    (folder / "region.v").write_text(circuit)
    (folder / "region_design.json").write_text(json.dumps(d, indent=2) + "\n")
    prove_region(folder, lib, "surf", 2)
    (folder / "relay.lib").write_text(pulse_schedule._proxy((1.4, 1.4, 3.4), 60))

    script = f"""read_liberty -lib -ignore_miss_func "{lib}"
read_liberty -lib relay.lib
read_verilog -sv -D WS4_MACRO_MAPPED -D WS4_SURF "{RTL / 'ws4_macro.sv'}" region.v
synth -top ws4_dot_macro -flatten -noabc
dfflegalize -cell $_DFF_P_ 01
dfflibmap -liberty "{lib}"
abc -dont_use sky130_fd_sc_hd__lpflow_* -dont_use sky130_fd_sc_hd__mux* -liberty "{lib}"
splitnets
clean -purge
delete t:$scopeinfo
check -assert
write_json full.json
"""
    (folder / "map.ys").write_text(script)
    run(folder, ["yosys", "map.ys"], "map.log")

    top = json.loads((folder / "full.json").read_text())["modules"]["ws4_dot_macro"]
    rename = []
    for i, name in enumerate(top["cells"]):
        if (m := re.fullmatch(r"region\.(\w+)", name)):
            new = f"p30_{m.group(1)}"
        elif (m := re.fullmatch(r"gen_in\[(\d+)\]\.u_aq", name)):
            new = f"aq_{m.group(1)}"
        elif (m := re.fullmatch(r"gen_in\[(\d+)\]\.u_wq", name)):
            new = f"wq_{m.group(1)}"
        elif (m := re.fullmatch(r"gen_out\[(\d+)\]\.u_dq", name)):
            new = f"dq_{m.group(1)}"
        elif name == "u_clkbuf":
            new = "clk_root"
        else:
            new = f"wmux_{i}"
        rename.append(f"rename {name} {new}")
    (folder / "names.ys").write_text(
        "read_json full.json\ncd ws4_dot_macro\n" + "\n".join(rename)
        + "\nrename -hide w:*\nrename -enumerate\ncd ..\n"
        + "write_verilog -noattr -noexpr mapped.v\nwrite_json mapped.json\n"
    )
    run(folder, ["yosys", "names.ys"], "names.log")

    cells = json.loads((folder / "mapped.json").read_text())["modules"]["ws4_dot_macro"]["cells"]
    counts = Counter(cell["type"] for cell in cells.values())
    if any(not n.isidentifier() for n in cells):
        raise ValueError("escaped instance names after macro mapping")
    for bank, want in ((0, 15), (1, 10)):
        relays = [n for n, c in cells.items() if n.startswith(f"p30_l{bank}_") and c["type"] == mapper.RELAY]
        if len(relays) != want:
            raise ValueError(f"bank {bank}: expected {want} relays, found {len(relays)}")
    for prefix, want in (("aq_", 16), ("wq_", 16), ("dq_", 10)):
        found = sum(1 for n in cells if n.startswith(prefix))
        if found != want:
            raise ValueError(f"{prefix}: expected {want} FFs, found {found}")
    models.generate(lib, set(counts) - {mapper.RELAY})
    (folder / "macro_meta.json").write_text(json.dumps(dict(inv_stages=inv_stages), indent=2) + "\n")
    print(f"Mapped ws4_dot_macro (inv_stages={inv_stages}): {sum(counts.values())} cells "
          f"({len(d['cells'])} region + 42 boundary FFs + "
          f"{sum(counts.values()) - len(d['cells']) - 42} weight-mux cells)", flush=True)


def expose_pdn_stripes(folder):
    """Expose full-height met4 VDD/VSS stripes from routed.def in ws4_dot_macro.lef.

    OpenROAD write_abstract_lef emits only 0.3 um edge stubs for met4 power stripes,
    preventing top-level met5 PDN stripes from dropping via4 onto the macro interior.
    """
    def_text = (folder / "routed.def").read_text()
    spec = re.search(r"SPECIALNETS \d+ ;(.*?)END SPECIALNETS", def_text, re.S)
    if not spec:
        raise ValueError("missing SPECIALNETS in routed.def")
    stripes = {"VDD": [], "VSS": []}
    cur = None
    for line in spec.group(1).splitlines():
        if (m := re.match(r"^\s*-\s+(VDD|VSS)\b", line)):
            cur = m.group(1)
        elif cur and "SHAPE STRIPE" in line:
            m = re.search(r"met4\s+(\d+)\s+\+\s+SHAPE STRIPE\s+\(\s*(\d+)\s+(\d+)\s*\)\s+\(\s*(\d+)\s+(\d+)\s*\)", line)
            if m:
                w, x0, y0, x1, y1 = (int(v) / 1000.0 for v in m.groups())
                if x0 != x1:
                    raise ValueError(f"expected vertical met4 stripe, got {line}")
                stripes[cur].append((round(x0 - w / 2, 4), round(min(y0, y1), 4),
                                     round(x0 + w / 2, 4), round(max(y0, y1), 4)))
    if not stripes["VDD"] or not stripes["VSS"]:
        raise ValueError(f"missing met4 VDD/VSS stripes in routed.def: {stripes}")

    lef_path = folder / "ws4_dot_macro.lef"
    lef = lef_path.read_text()
    for net in ("VSS", "VDD"):
        rects = "\n".join(f"        RECT  {x0:g} {y0:g} {x1:g} {y1:g} ;" for x0, y0, x1, y1 in stripes[net])
        pattern = rf"(  PIN {net}\n    DIRECTION INOUT ;\n    USE (?:POWER|GROUND) ;\n    PORT\n      LAYER met4 ;\n)(?:        RECT .*?;\n)+(    END\n  END {net})"
        lef, n = re.subn(pattern, rf"\1{rects}\n\2", lef)
        if n != 1:
            raise ValueError(f"failed to update PIN {net} in {lef_path}")

    # Remove any OBS LAYER met4 rects that overlap the exposed VDD/VSS stripes (+0.3 um spacing).
    m_obs = re.search(r"(    LAYER met4 ;\n)((?:     RECT .*?;\n)+)", lef)
    if m_obs:
        cuts = sorted((x0 - 0.3, x1 + 0.3) for rects in stripes.values() for x0, _, x1, _ in rects)
        new_rects = []
        for line in m_obs.group(2).splitlines():
            rm = re.search(r"RECT\s+([0-9.]+)\s+([0-9.]+)\s+([0-9.]+)\s+([0-9.]+)\s*;", line)
            if not rm:
                continue
            ox0, oy0, ox1, oy1 = map(float, rm.groups())
            cur_x = ox0
            for cx0, cx1 in cuts:
                if cx1 <= cur_x or cx0 >= ox1:
                    continue
                if cx0 > cur_x + 0.01:
                    new_rects.append((round(cur_x, 4), oy0, round(min(cx0, ox1), 4), oy1))
                cur_x = max(cur_x, cx1)
            if ox1 > cur_x + 0.01:
                new_rects.append((round(cur_x, 4), oy0, ox1, oy1))
        obs_rects = "\n".join(f"     RECT  {a:g} {b:g} {c:g} {d:g} ;" for a, b, c, d in new_rects) + "\n"
        lef = lef[:m_obs.start()] + m_obs.group(1) + obs_rects + lef[m_obs.end():]
    lef_path.write_text(lef)


def route_macro(folder):
    locks = ROOT / "build"
    (locks / "surfing").mkdir(exist_ok=True, parents=True)
    with (locks / "surfing/spice.lock").open("a") as spice, (locks / "route.lock").open("a") as rlock:
        fcntl.flock(spice, fcntl.LOCK_EX)
        fcntl.flock(rlock, fcntl.LOCK_EX)
        shutil.copyfile(HERE / "macro.tcl", folder / "macro.tcl")
        run(folder, [os.environ["OPENROAD"], "-no_init", "-threads", "4", "-exit", "macro.tcl"],
            "openroad.log", RELAY_LEF=str(RELAY_LEF))
    expose_pdn_stripes(folder)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--inv-stages", type=int, default=4)
    args = parser.parse_args()
    folder = args.out.resolve()
    lib = Path(os.environ["SKY130HD"]).resolve() / LIB
    synth_macro(folder, lib, inv_stages=args.inv_stages)
    route_macro(folder)


if __name__ == "__main__":
    main()
