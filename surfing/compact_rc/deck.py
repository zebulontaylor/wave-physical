"""Cut two compact adders with their shared launch and assist paths."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
SURF = HERE.parent
sys.path.insert(0, str(SURF.parent))
from surfing.compact.design import circuit, drive
from surfing.extracted.cone import cone
from surfing.extracted.network import annotate
from surfing.extracted.run import simulate, stage
from surfing.layout.deck import remap, shared
from surfing.wires.build import connectivity, macro_text

ROOT = SURF.parent / "build/surfing"
ROUTE = ROOT / "compact_route/cut2_short"
BUILD = ROOT / "compact_rc"
STOP_PS = 5000
NARROW = {"tight": "autocell", "folded": "cell_shrink",
          "trimmed": "relay_trim", "relay_and": "relay_trim"}
GENERATED = {"auto": ("control", "weak"), **dict.fromkeys(NARROW, ("narrow",))}


def model_folder(profile):
    return NARROW.get(profile, "autocell" if profile == "auto" else "dense")


def control_folder(lib):
    return "io_shrink" if lib == "controls" else "autocell"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def generated_controls(route, g):
    """Check exact timing, launcher and receiver masters against the route."""
    libraries = GENERATED.get(g["profile"])
    if g["control_profile"] == "controls" and g["profile"] in NARROW:
        libraries = ("controls",)
    if not libraries or g["control_profile"] != libraries[0]:
        raise ValueError("expected generated logic and control")
    source = SURF/control_folder(libraries[0])
    support = route/"support.lef"
    if digest(support) != g["support_sha256"]:
        raise ValueError("unexpected routed support cells")
    for lib in libraries:
        if digest(source/f"{lib}.spice") != g[f"{lib}_spice_sha256"]:
            raise ValueError(f"unexpected generated {lib} devices")
    masters = g["physical_kinds"]
    if masters.keys() != g["cells"].keys():
        raise ValueError("missing physical master assignment")
    aliases = {}
    for lib in libraries:
        text = (source/f"{lib}.lef").read_text()
        for kind in re.findall(r"^MACRO (\w+)$", text, re.M):
            aliases[kind] = macro_text(text, kind)
    for kind in set(masters.values()):
        if kind.startswith(("inv_", "surf_rx", "surf_tap_")):
            if aliases.get(kind) != macro_text(support.read_text(), kind):
                raise ValueError(f"routed {kind} differs from the generated layout")
    return dict(masters=masters, ladder=g["ladder"], libraries=libraries)


def source_circuit(g, corner):
    d = circuit("cut2", 480, corner=corner, name=g["design"])
    if g.get("padfree"):
        from surfing.padfree.route import remove_pads
        d = dict(d, deck=remove_pads(d["deck"]))
    return d


def design(route=ROUTE, corner="tt"):
    g = json.loads((route/"graph.json").read_text())
    profile = g["profile"]
    local = g["topology"] == "local_tx2"
    if (g["design"] not in ("tile", "dot4") or (g["topology"] != "cut2" and not local)
            or profile not in ("short", "inset", *GENERATED)):
        raise ValueError("expected a compact cut2 dot product or tile")
    if local:
        from surfing.compact_rc.tile import circuit as replicate
        source = route.with_name(g["source_trial"])
        dot = json.loads((source/"graph.json").read_text())
        if (dot["design"] != "dot4" or dot["topology"] != "cut2" or dot["profile"] != profile or
                dot.get("control_profile") != g.get("control_profile")):
            raise ValueError("local TX2 tile requires the matching standalone dot library")
        for path, key in (("placed.def", "source_placement_sha256"), ("routed.spef", "source_spef_sha256")):
            if digest(source/path) != g[key]:
                raise ValueError(f"unexpected source dot {path}")
        d = replicate(480, source=source)
    else:
        d = source_circuit(g, "tt")
    if d["deck"] != (route/"source.spice").read_text():
        from surfing.grouping.compact import reapply
        d = dict(d, deck=reapply(d["deck"], g))
    if (digest(route/"source.spice") != g["deck_sha256"]
            or d["deck"] != (route/"source.spice").read_text()):
        raise ValueError("unexpected nominal deck")
    folder = model_folder(profile)
    for key, file in (("layout", f"{folder}/{profile}.lef"),
                      ("dense_spice", f"{folder}/{profile}.spice")):
        if digest(SURF/file) != g[key+"_sha256"]:
            raise ValueError(f"unexpected {file}")
    alternate = route/"alternate.lef"
    if digest(alternate) != g["alternate_sha256"]:
        raise ValueError("unexpected alternate LEF")
    tx = "surf_tx4" if g["design"] == "tile" and not local else "surf_tx2"
    control = "control_profile" in g
    if not control and digest(SURF/"layout/support.lef") != g["support_sha256"]:
        raise ValueError("unexpected support layout")
    tx_lef = "layout/alternate.lef"
    if control:
        lib = g["control_profile"]
        tx_lef = f"{control_folder(lib)}/{lib}.lef"
    for kind, file in ((tx, tx_lef), ("sxor3", f"{folder}/{profile}.lef")):
        if macro_text(alternate.read_text(), kind) != macro_text((SURF/file).read_text(), kind):
            raise ValueError(f"unexpected {kind} macro")
    if corner != "tt":
        from surfing.grouping.compact import reapply
        d = replicate(480, corner, source=source) if local else source_circuit(g, corner)
        if connectivity(d["deck"])["branches"] != g["branches"]:
            d = dict(d, deck=reapply(d["deck"], g))
    if control:
        d["generated"] = generated_controls(route, g)
    actual = connectivity(d["deck"])
    for key in ("ports", "cells", "nets", "branches"):
        if actual[key] != g[key]:
            raise ValueError(f"changed physical {key}")
    return d, g


def select(d, graph, route=ROUTE, carries=()):
    """Choose the smallest and largest worst data spans before inspecting the SPEF."""
    placed = (route/"placed.def").read_text()
    if "UNITS DISTANCE MICRONS 1000 ;" not in placed:
        raise ValueError("unknown placement units")
    pattern = r"- (\w+) (\w+) \+ (?:PLACED|FIXED) \( (\d+) (\d+) \)"
    coords = {name:(int(x) + 230 * graph["widths"][kind], int(y))
              for name, kind, x, y in re.findall(pattern, placed)}

    def hpwl(i):
        # Every rail in the pair reaches the same cell centers.
        def cells(rail):
            return {pin.split(":")[0] for pin in graph["nets"][f"{rail}{i}"]}
        if cells("t") != cells("n"):
            raise ValueError("asymmetric rail destinations")
        points = [coords[k] for k in cells("t")]
        return sum(max(axis)-min(axis) for axis in zip(*points))

    gates = {n["id"]:n for n in d["graph"]["nodes"]}
    rows, parity = [], {}
    for i, gate in gates.items():
        half = gate["op"] == "sand" and i in carries
        if gate["level"] != 2 or (gate["op"] != "smaj" and not half):
            continue
        args = gate["args"]
        peer, kind = (i-1, "sxor") if half else (i+1, "sxor3")
        if gates[peer]["op"] != kind or args != gates[peer]["args"]:
            raise ValueError("unpaired carry and sum")
        indices = {*args, i, peer, *(j for a in args for j in gates[a]["args"])}
        parity[i] = peer
        spans = [hpwl(j) for j in indices]
        rows.append((max(spans), sum(spans), i))
    rows.sort()
    selected = [row for row in rows if row[2] in carries] if carries else [rows[0], rows[-1]]
    if carries and len(selected) != len(carries):
        raise ValueError("choose unique second-level adder carry indices")
    details = [dict(carry=i, parity=parity[i], max_span_um=mx/1000, sum_um=total/1000)
               for mx, total, i in selected]
    return dict(adders=len(rows), selected=details, placement_sha256=digest(route/"placed.def"))


def layout(d, profile):
    if profile == "strong":
        if (SURF/"dense/strong.lef").read_bytes() != (SURF/"dense/short.lef").read_bytes():
            raise ValueError("stronger keeper changed physical pin access")
    folder = model_folder(profile)
    model = f"{folder}/{profile}.spice"
    support = ("layout/support.spice", "layout/fanout.spice", "layout/taper.spice")
    if "generated" in d:
        support = tuple(f"{control_folder(lib)}/{lib}.spice" for lib in d["generated"]["libraries"])
    files = {file:shared((SURF/file).read_text()) for file in (model, *support)}
    text = d["deck"]
    for lib in d["libs"]:
        directive = f'.include "{Path(lib).name}"\n'
        if text.count(directive) != 1:
            raise ValueError(f"unexpected include {lib}")
        text = text.replace(directive, "")
    includes = "".join(f'.include "{Path(file).name}"\n' for file in files)
    text = text.replace("Vdd vdd", includes+"Vdd vdd")
    text = remap(text.replace(" vdd inv wn=1.15\n", " vdd inv_115\n"))
    d = dict(d, deck=text, libs=[], cell_files={Path(k).name:v for k,v in files.items()})
    return tune(d, d["generated"]["ladder"]) if "generated" in d else d


def tune(d, ladder=(), tx=None, clk2=None):
    """Use interchangeable layouts without changing any wire or device pin."""
    text = d["deck"]
    d = dict(d, cell_files=d["cell_files"].copy(), annotation=d["annotation"].copy())
    if "generated" in d:
        settings = d["generated"]
        if clk2 or tx or (ladder and list(ladder) != settings["ladder"]):
            raise ValueError("use the routed generated masters")
        if d["annotation"].get("generated_masters"):
            return d
    if clk2 and not ladder:
        raise ValueError("specify the base ladder before changing clk2")
    if tx:
        replacement = ROOT/"compact_wire"/tx
        new = macro_text((replacement/"fanout.lef").read_text(), "surf_tx4")
        if new != macro_text((SURF/"layout/alternate.lef").read_text(), "surf_tx4"):
            raise ValueError("TX4 geometry changed")
        d["cell_files"]["fanout.spice"] = shared((replacement/"fanout.spice").read_text())
        d["annotation"]["tx"] = tx
    if ladder:
        from surfing.tree.routed import SIZES
        widths = set(ladder) | ({clk2} if clk2 else set())
        if widths - set(SIZES):
            raise ValueError("unsupported inverter size")
        lines, changed, depth = text.splitlines(), 0, 0
        for i, line in enumerate(lines):
            match = re.match(r"Xb\d+_(neg|clk)(\d+) ", line)
            if not match:
                continue
            stage = int(match[2]) - int(match[1] == "clk")
            depth = max(depth, stage+1)
            width = ladder[min(stage, len(ladder)-1)]
            if clk2 and match[1] == "clk" and stage == 1:
                width = clk2
            if not re.search(r" inv_\d{3}$", line):
                raise ValueError("expected a layout timing inverter")
            lines[i] = line[:-3] + f"{width:03d}"
            changed += lines[i] != line
        if len(ladder) > depth:
            raise ValueError("profile extends beyond the timing ladder")
        sizes = dict(changed=changed, area_um2=0, widths_nm=[10*n for n in ladder])
        if clk2:
            sizes["clk2_nm"] = 10*clk2
        d["annotation"]["ladder"] = sizes
        for width in sorted(widths) if "generated" not in d else ():
            kind = f"inv_{width:03d}"
            stem = {50:"weak", 55:"weak", 115:"taper", 130:"drive"}.get(width)
            if stem:
                new = macro_text((SURF/f"layout/{stem}.lef").read_text(), kind)
                if new.replace(kind, "inv") != macro_text((SURF/"layout/support.lef").read_text(), "inv"):
                    raise ValueError("inverter geometry changed")
                name = f"{stem}.spice"
                if name not in d["cell_files"]:
                    d["cell_files"][name] = shared((SURF/"layout"/name).read_text())
                    lines.insert(1, f'.include "{name}"')
        text = "\n".join(lines)+"\n"
    if "generated" in d:
        actual = {line.split()[0].lower():line.split()[-1] for line in text.splitlines()
                  if line.startswith("X")}
        wanted = {name:kind for name, kind in settings["masters"].items()
                  if name.startswith("x")}
        if actual != wanted:
            raise ValueError("SPICE and routed generated cell assignments differ")
        d["annotation"]["generated_masters"] = len(actual)
    return dict(d, deck=text)


def wired(mode, route, profile, period=480, offset=70):
    d, graph = design(route)
    if graph["profile"] != ("short" if profile == "strong" else profile):
        raise ValueError("device model differs from routed cell layout")
    if period != 480:
        from surfing.grouping.compact import reapply
        d = circuit("cut2", period, name=graph["design"])
        if connectivity(d["deck"])["branches"] != graph["branches"]:
            d = dict(d, deck=reapply(d["deck"], graph))
    d = drive(d, offset)
    if d["source"]["stop_ps"] != STOP_PS+5*(period-480) or len(d["source"]["words"]) != 6:
        raise ValueError("expected six compact launches")
    if mode == "ideal":
        d["annotation"] = dict(ideal=True, graph_sha256=digest(route/"graph.json"))
    elif mode == "rc":
        d = annotate(d, route)
    else:
        raise ValueError(mode)
    d["annotation"]["profile"] = profile
    return d, graph


def connected(mode="rc", route=ROUTE, profile="strong"):
    """Use stage() and simulate() from surfing.extracted.run for the whole tile."""
    d, _ = wired(mode, route, profile)
    d = layout(d, profile)
    prefix, control = d["deck"].split(".control\n")
    tran, = (s for s in control.splitlines() if s.startswith("tran "))
    d["deck"] = prefix + ".control\nset num_threads=1\n.endc\n." + tran + "\n.end\n"
    return d


def prepare(mode, route=ROUTE, profile="strong", period=480, offset=70, ladder=(), tx=None,
            assist_ff=0, carries=(), clk2=None):
    d, graph = wired(mode, route, profile, period, offset)
    if d["name"] != "tile":
        raise ValueError("the adder cut expects the TX4 tile")
    selection = select(d, graph, route, carries)
    gates = [row[k] for row in selection["selected"] for k in ("carry", "parity")]
    d = layout(cone(d, graph, gates, d["source"]["stop_ps"]), profile)
    d = tune(d, ladder, tx, clk2)
    if assist_ff:
        if not tx or mode != "rc":
            raise ValueError("an assist needs a routed TX variant")
        from surfing.compact_wire.probe import assist
        d = assist(d, route, assist_ff)
        d["annotation"]["unrouted_assist_ff"] = assist_ff
    return dict(d, mode=mode, targets=gates, selection=selection)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["ideal", "rc"])
    parser.add_argument("--profile", choices=("strong", "short", "inset"), default="strong")
    parser.add_argument("--measure-only", action="store_true")
    parser.add_argument("--ladder", type=int, nargs="+", default=())
    parser.add_argument("--clk2", type=int)
    parser.add_argument("--carries", type=int, nargs="+", default=())
    parser.add_argument("--tx")
    parser.add_argument("--assist-ff", type=int, default=0)
    parser.add_argument("--route", type=Path)
    parser.add_argument("--period", type=int, default=480)
    parser.add_argument("--offset", type=int, default=70)
    parser.add_argument("--name")
    args = parser.parse_args()
    route = args.route or (ROUTE.parent/"cut2_inset" if args.profile == "inset" else ROUTE)
    if any(name and not re.fullmatch(r"[A-Za-z_0-9-]+", name) for name in (args.name, args.tx)):
        parser.error("choose plain directory names")
    changed = args.carries or args.ladder or args.tx or args.route or args.period != 480 or args.offset != 70
    if changed and not args.name:
        parser.error("use --name for a new test")
    d = prepare(args.mode, route, args.profile, args.period, args.offset, args.ladder,
                args.tx, args.assist_ff, args.carries, args.clk2)
    dest = BUILD/(args.name or f"{args.profile}_{args.mode}")
    if not args.measure_only:
        stage(d, dest)
        print(dest, d["targets"], d["active_cells"], d["load_cells"], flush=True)
        simulate(dest)
    from surfing.compact_rc.measure import report
    result = report(d, dest)
    (dest/"results.json").write_text(json.dumps(result, indent=2, allow_nan=False)+"\n")
    print(result["verdict"], dest/"results.json")


if __name__ == "__main__":
    main()
