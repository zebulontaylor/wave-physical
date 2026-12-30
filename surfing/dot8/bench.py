"""Drive two unsigned dot products through one registered SKY130 route."""

import re
import sys
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from surfing.burst_clock.generator import DEFAULT_TRIM, Trim, burst, cells
from surfing.readout import registered as reg
from surfing.root_drive import drive

HERE = Path(__file__).resolve().parent
ROUTE = HERE.parents[1] / "build/surfing/registered_route/dot4_reg"
PERIOD = 6200
FIRST = 800
VDD = 1.8
MASK = 2**32 - 1
PATTERNS = {
    "switch": [(0xFFFF0000, 0x0000FFFF)],
    "cpu": [(0xFEDCBA91, 0x12345678), (MASK, MASK)],
    "restart": [(0xFEDCBA91, 0x12345678), (MASK, MASK), None, (0x10000, 0x10000)],
}


def halves(operands):
    a, b = operands
    return [(a >> k & 65535) | (b >> k & 65535) << 16 for k in (0, 16)]


def pwl(name, changes, ramp=80, start=0):
    command = f"V{name} {name} 0 PWL(0 {start * VDD:g}"
    for t, level in changes:
        if start != level:
            command += f" {t - ramp // 2}p {start * VDD:g} {t + ramp // 2}p {level * VDD:g}"
            start = level
    return command + ")"


def stimulus(slots):
    times = [FIRST + j * PERIOD for j in range(len(slots) + 1)]
    rows = [
        pwl("reset", [(200, 0)], start=1),
        pwl("slow_clk", [(t + delta, level) for t in times for delta, level in ((0, 1), (380, 0))], 100),
    ]
    inputs = [halves(pair) if pair else [0, 0] for pair in slots] + [[0, 0]]
    rows.append(
        pwl("request", [(t - 400, int(pair is not None)) for t, pair in zip(times, [*slots, None])])
    )
    for i in range(64):
        rows.append(
            pwl(f"in{i}", [(t - 400, w[i // 32] >> (i % 32) & 1) for t, w in zip(times, inputs)], 100)
        )
    return rows


def hardware():
    route = reg.read(HERE.parent / "registered_route/dot4_reg.json")["route"]
    sites = {k: row["sites"] for k, row in reg.read(HERE.parent / "area/hd.json")["cells"].items()}
    sites["dlxtn_1"] = route["widths"]["sky130_fd_sc_hd__dlxtn_1"]
    parts = {"macro": dict(count=route["physical_cells"], cell_area_um2=route["cell_area_um2"])}
    groups = {
        "driver": {"clkinv_2": 1, "bufinv_16": 1},
        "burst": cells(),
        "wrapper": Counter(line.split()[-1] for line in wrapper() if line.startswith("X")),
    }
    for name, group in groups.items():
        area = sum(sites[k] * n for k, n in group.items()) * 0.46 * 2.72
        parts[name] = dict(cells=group, count=sum(group.values()), cell_area_um2=round(area, 4))
    return dict(
        parts=parts,
        cell_area_um2=round(sum(x["cell_area_um2"] for x in parts.values()), 4),
        count=sum(x["count"] for x in parts.values()),
    )


def wrapper():
    rows = []
    probes = ["reset", "slow_clk", "request", "select", "clk"]

    def cell(out, kind, *pins, ff=1):
        rows.append(f"Xw_{out} {' '.join(pins)} 0 0 vdd vdd {out} {kind}")
        rows.append(f"Cw_{out} {out} 0 {ff}f")
        probes.append(out)

    for i in range(64):
        # The CPU clock and operand waveforms are specified at the input DFF pins.
        probes.append(f"in{i}")
        cell(f"held{i}", "dfxtp_1", "slow_clk", f"in{i}", ff=2)

    rows.extend(["Csel select 0 2f", "Ctap clk 0 1f"])
    cell("sa", "clkinv_2", "select", ff=3)
    cell("sd", "clkinv_4", "sa", ff=5)
    cell("se", "clkinv_4", "sd", ff=5)
    cell("selhi", "inv_8", "se", ff=8)
    cell("sb", "clkinv_2", "select", ff=2)
    cell("sc", "clkinv_4", "sb", ff=2)
    cell("sf", "clkinv_4", "sc", ff=5)
    cell("sg", "clkinv_4", "sf", ff=18)
    cell("sello", "inv_8", "sg", ff=8)
    for i in range(32):
        cell(f"ml{i}", "nand2_1", f"held{i}", "sello")
        cell(f"mh{i}", "nand2_1", f"held{i + 32}", "selhi")
        cell(f"mux{i}", "nand2_1", f"ml{i}", f"mh{i}", ff=1)
        cell(f"ext{i}", "clkbuf_4", f"mux{i}", ff=2)

    # Early and late Q groups have distinct valid intervals on the route.
    cell("savea", "clkinv_2", "clk", ff=2)
    cell("saveb", "clkinv_4", "savea", ff=3)
    cell("save0", "clkinv_4", "saveb", ff=4)
    cell("savec", "clkinv_4", "save0", ff=2)
    cell("saved", "clkinv_4", "savec", ff=3)
    cell("savee", "clkinv_4", "saved", ff=3)
    cell("save1", "clkinv_4", "savee", ff=3)
    for i in range(10):
        probes.append(f"out{i}")
        cell(f"first{i}", "dfxtp_1", f"save{int(i >= 7)}", f"out{i}", ff=6)
    rows.append(".save " + " ".join(f"v({p})" for p in probes[:19]))
    for i in range(19, len(probes), 20):
        rows.append(".save " + " ".join(f"v({p})" for p in probes[i : i + 20]))
    return rows


def circuit(slots, pilot=False, *, trim=DEFAULT_TRIM):
    words = []
    for pair in slots:
        if pair:
            lo, hi = halves(pair)
            words.extend([lo, hi, hi, hi, hi])
    if pilot:
        d = drive.probe.pilot(ROUTE)
        stop = 3450
        outputs = [f"Vstatic{i} out{i} 0 0" for i in range(10)]
    else:
        d = reg.circuit(ROUTE)
        stop = FIRST + PERIOD * len(slots) + 780
        outputs = ["Rreset reset clear 20"] + [f"Cout{i} out{i} 0 6f" for i in range(10)]
    d = drive.attach(d, 1)
    lines = d["deck"].splitlines()
    begin = lines.index("Vclk clk 0 PWL(0 0")
    end = next(i for i, line in enumerate(lines[begin:], begin) if line.startswith(("X", "Cpad")))
    lines[begin:end] = [
        *stimulus(slots),
        *burst(trim),
        *wrapper(),
        *outputs,
        ".save i(vdd) v(burst_en) v(burst_enq)",
    ]
    # A .nodeset is a DC initial guess. No source forces these unreset flops
    # or the selector after the DC solution.
    qnames = [*(f"xw_held{i}" for i in range(64)), *(f"xw_first{i}" for i in range(10))]
    if not pilot:
        qnames.extend(f"xout{i}" for i in range(10))
    guesses = [f".nodeset v({name}.a_891_413#)=0 v({name}.a_1059_315#)=1.8" for name in qnames]
    lines[-5:-5] = [*guesses, ".nodeset v(burst_lq)=0 v(burst_lqn)=1.8 v(select)=0 v(clk)=0"]
    # Bypass both zero-volt current meters. The measured Vdd current
    # includes the wrapper, generator, driver and routed arithmetic.
    merged = []
    for line in lines:
        if line.startswith(("Vburst ", "Vsense ", "Hburst ", "Hmeter ")):
            continue
        merged.append(re.sub(r"\b(burst_vdd|rail)\b", "vdd", line.replace(" v(amps)", "")))
    lines = merged
    expected_sources = ["Vdd", "Vreset", "Vslow_clk", "Vrequest", *(f"Vin{i}" for i in range(64))]
    if pilot:
        expected_sources.extend(f"Vstatic{i}" for i in range(10))
    sources = [line.split()[0] for line in lines if line.upper().startswith("V")]
    if sources != expected_sources or not lines[-2].startswith(".tran "):
        raise ValueError("unexpected ideal source or transient control")
    lines[-2] = f".tran 5p {stop}p 0 5p"
    return dict(d, deck="\n".join(lines) + "\n", source={"stop_ps": stop, "words": words}, slots=slots)


def main():
    from surfing.dot8.measure import collect

    parser = ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--case", choices=("cpu", "restart"), default="cpu")
    parser.add_argument("--simulate", action="store_true")
    parser.add_argument(
        "--select-ff",
        type=float,
        default=DEFAULT_TRIM.select,
        help="effective load on the generator's set_n net in fF",
    )
    args = parser.parse_args()
    design = circuit(PATTERNS[args.case], trim=Trim(select=args.select_ff))
    if args.simulate:
        reg.simulate(design, args.dest)
    row = collect(design, args.dest)
    print(row["reads"], row["errors"])
    for key, bank in row["banks"].items():
        print(key, bank["slack_ps"])
    print("ordered driver pulses", row["arithmetic"].get("ordered_driver_pulses"))
    return int(not row["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
