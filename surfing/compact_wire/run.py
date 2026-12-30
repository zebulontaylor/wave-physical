"""Simulate the complete cut2 tile with distributed OpenRCX signal wires."""

from argparse import ArgumentParser
import json
import os
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.compact_rc.deck import ROUTE, design, drive, layout, tune
from surfing.extracted.network import annotate, pin_names
from surfing.extracted.run import simulate, stage
from surfing.tile.run import stimuli

BUILD = ROUTE.parents[1] / "compact_wire"


def carry_words():
    """Toggle all ten bits of row 0, column 1 through 511 and 512."""
    vectors = [(0x14FF, 0xAAAA, 0xCCCC), (0x24FF, 0x5555, 0x3333),
               (0x14FF, 0x5555, 0x3333), (0x24FF, 0xAAAA, 0xCCCC)]
    return [0, 2**64-1] + [col1 << 48 | col0 << 32 | row1 << 16 | 0x1FFF
                           for col1, col0, row1 in vectors]


def input_bits(d):
    mapping = d.get("tx_bits", range(len(d["groups"])))
    pins = range(len(set(mapping)))
    if len(mapping) != len(d["groups"]) or set(mapping) != set(pins):
        raise ValueError("expected contiguous D pins and a bit per transmitter")
    return pins


def stimulus(d, n, period, offset, *, carry_read=None):
    """Change only the external waveforms and the drain time."""
    src = d["source"]

    def waveforms(words, interval):
        roots = [src["rise_ps"] + i*interval for i in range(len(words))]
        return "\n".join(stimuli(input_bits(d), words, roots, interval, d["supply_v"]))

    words = src["words"][:n]
    if carry_read is not None:
        if d["name"] != "tile" or n != 6 or carry_read <= 20 or carry_read % 10:
            raise ValueError("carry stress requires six tile words and a fixed read on a 10 ps grid")
        words = carry_words()
        d = dict(d, carry_read_ps=carry_read)
    if not 2 <= n <= len(src["words"]) or period < 240 or abs(offset) >= period//2:
        raise ValueError("expected two to six launches and data centered within half a period")
    old = waveforms(src["words"], src["period_ps"])
    if d["deck"].count(old) != 1:
        raise ValueError("unexpected input sources")
    stop = src["rise_ps"] + (n-1)*period + max(2400, 3*period+100)
    deck = d["deck"].replace(old, waveforms(words, period))
    source = dict(src, period_ps=period, words=words, stop_ps=stop)
    # drive counts logical D sources. Several local transmitters may share one D.
    ports = dict(d, deck=deck, source=source, groups=input_bits(d))
    return dict(drive(ports, offset), groups=d["groups"])


def prepare(route, profile, n, period, offset, coupled=False, nominal=False, repair=False,
            heavy=False, assisted=False, *, corner="tt", carry_read=None):
    d, graph = design(route, corner)
    if graph["profile"] != ("short" if profile == "strong" else profile):
        raise ValueError("profile does not match the route")
    d = stimulus(d, n, period, offset, carry_read=carry_read)
    if nominal:
        if coupled:
            raise ValueError("coupling requires a routed deck")
        d = layout(dict(d, annotation=dict(ideal=True)), profile)
        roots = ["clk"]
        extra = [f"d{i}" for i in input_bits(d)]
    else:
        d = layout(annotate(d, route, coupled), profile)
        names = pin_names(graph)
        roots = [names[k] for k, role in graph["nets"]["clk"].items() if role == "input"]
        extra = roots
    if repair or heavy:
        if d["name"] != "tile":
            raise ValueError("TX4 substitutions require the tile")
        tx = "tx1200_420" if heavy else "tx1150_420"
        d = tune(d, (50, 50, 70, 80, 95), tx, clk2=130 if heavy else None)
    if assisted:
        from surfing.compact_wire.probe import assist
        if nominal or d["name"] != "tile":
            raise ValueError("assist sizing requires routed TX4 loads")
        d = tune(d, (55, 55, 70, 80, 95), "tx1150_1150")
        d = assist(d, route, 25)
        sizes = d["annotation"]["extra_inverters"].values()
        area = sum(4 if x == 115 else 5 for x in sizes)*.46*5.44
        d["annotation"].update(unrouted_assist_ff=25, extra_area_um2=round(area, 4))
    prefix, _ = d["deck"].split(".control\n")
    step, stop = d["step_ps"], d["source"]["stop_ps"]
    deck = (prefix + ".save " + " ".join(f"v({p})" for p in extra) +
            f"\n.control\nset num_threads=1\n.endc\n.tran {step}p {stop}p 0 {step}p\n.end\n")
    d["annotation"].update(profile=profile, instances=len(graph["cells"]),
                           nets=len(graph["nets"]), cell_area_um2=graph["cell_area_um2"])
    return dict(d, deck=deck, roots=roots)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("name")
    parser.add_argument("--profile", choices=["strong", "short", "inset"], default="strong")
    parser.add_argument("--route", type=Path)
    parser.add_argument("--period", type=int, default=480)
    parser.add_argument("--offset", type=int, default=70)
    parser.add_argument("--count", type=int, default=3)
    parser.add_argument("--carry-read", type=int, help="exercise the 511/512 transition at a fixed read delay (ps)")
    parser.add_argument("--coupled", action="store_true")
    parser.add_argument("--nominal", action="store_true")
    tuning = parser.add_mutually_exclusive_group()
    tuning.add_argument("--repair", action="store_true", help="1.15 µm TX4 with retimed ladder")
    tuning.add_argument("--heavy", action="store_true", help="1.20 µm TX4 and 1.30 µm clk2")
    tuning.add_argument("--assisted", action="store_true", help="unrouted extra TX drive")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--prefix", action="store_true")
    mode.add_argument("--measure", action="store_true")
    mode.add_argument("--stage", action="store_true")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_-]+", args.name):
        parser.error("choose a single build directory name")
    dest = BUILD / args.name
    route = args.route or (ROUTE.parent/"cut2_inset" if args.profile == "inset" else ROUTE)
    d = prepare(route, args.profile, args.count, args.period, args.offset,
                args.coupled, args.nominal, args.repair, args.heavy, args.assisted,
                carry_read=args.carry_read)
    if not args.measure and not args.prefix:
        stage(d, dest)
        print(dest, d["annotation"], flush=True)
        if args.stage:
            return
        os.nice(10)
        simulate(dest)
    from surfing.compact_wire.measure import report
    result = report(d, dest, args.prefix)
    path = dest / ("prefix.json" if args.prefix else "results.json")
    path.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n")
    print(path, result["verdict"], result.get("errors", {}))
    return int(result["verdict"] == "fail")


if __name__ == "__main__":
    raise SystemExit(main())
