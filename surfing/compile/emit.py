"""Connect leveled bit graphs to the generated SKY130 pulse cells."""

from collections import Counter
from hashlib import sha256
import json
import re

from surfing.compact_route.route import AUTO, check_library, generated_controls
from surfing.extracted.network import annotate, pin_names
from surfing.layout.deck import shared
from surfing.pulses.chain import spine
from surfing.sweep import source
from surfing.tile.run import CORNERS, rail, stimuli
from surfing.tree.tree import BRANCH_FF, distribute
from surfing.wires.build import connectivity, macro_text

# One hardware recipe for all graphs and corners. Widths in 10 nm units.
LADDER = [55, 55, 80, 95, 115]
PERIOD_PS = {"tt": 720, "ff": 500, "ss": 2400}
ARITY = {"sand": 2, "sbuf": 1, "sxor": 2, "smaj": 3, "sxor3": 3}


def vectors(path):
    """Each line gives a packed input and an independent expected output in hex."""
    rows = []
    for j, line in enumerate(path.read_text().splitlines(), 1):
        fields = line.split()
        if len(fields) != 2 or not all(re.fullmatch(r"[0-9a-fA-F]+", x) for x in fields):
            raise ValueError(f"{path}:{j}: expected two unsigned hex words")
        rows.append(tuple(int(x, 16) for x in fields))
    return rows


def pair(i, invert=False):
    pins = rail(i)
    return pins[::-1] if invert else pins


def launch_ids(g):
    """Map each transmitter output pair to its bit of the packed input."""
    ids = g.get("input_bits", g["inputs"])
    if (len(ids) != len(g["inputs"]) or not ids or any(type(i) is not int for i in ids)
            or ids[0] != 0 or any(b-a not in (0, 1) for a, b in zip(ids, ids[1:]))
            or max(Counter(ids).values()) > 4):
        raise ValueError("expected one to four consecutive pairs per logical input bit")
    return ids


def levels(g):
    """Check the physical contract before using IDs in SPICE names."""
    inputs, outputs = g["inputs"], g["outputs"]
    if (not inputs or not outputs or inputs != list(range(len(inputs))) or
            any(type(i) is not int for i in inputs)):
        raise ValueError("expected contiguous inputs and at least one output")
    for role, ids in (("launch", range(launch_ids(g)[-1]+1)), ("capture", outputs)):
        if role in g and (len(g[role]) != len(ids) or len(set(g[role])) != len(ids)):
            raise ValueError(f"missing or duplicate {role} labels")
    layers = [inputs]
    uses = Counter()
    skipped = []

    def connect(ids, mask, previous, count):
        if (len(ids) != count or len(mask) != count or any(type(v) is not bool for v in mask)
                or any(type(i) is not int or not previous[0] <= i <= previous[-1] for i in ids)):
            raise ValueError("invalid gate arity, polarity or non-unit edge")
        uses.update(ids)

    for index, node in enumerate(g["nodes"], len(inputs)):
        level = node["level"]
        if (type(node["id"]) is not int or node["id"] != index or type(level) is not int
                or level <= 0 or level not in (len(layers)-1, len(layers))
                or node["op"] not in ARITY):
            raise ValueError(f"invalid gate {index} or level order")
        previous = layers[level-1]
        if level > 1 and g.get("relay_edges"):
            # A compacted circuit can span one omitted identity relay.
            # Match each such wire against the explicit list of sink pins.
            previous = [layers[level-2][0], previous[-1]]
            skipped.extend([index, j] for j, i in enumerate(node["args"])
                           if type(i) is int and i < layers[level-1][0])
        connect(node["args"], node["invert"], previous, ARITY[node["op"]])
        if level == len(layers):
            layers.append([])
        layers[level].append(index)
    if type(g["depth"]) is not int or not g["depth"] or g["depth"] != len(layers)-1:
        raise ValueError("incorrect graph depth")
    if skipped != g.get("relay_edges", []):
        raise ValueError("two-level wires differ from the recorded relay bypasses")
    # Early receivers can omit one or two final relays independently
    # of internal bypasses. All Q bits still share one read delay.
    lead = g.get("capture_lead", 0)
    if type(lead) is not int or lead not in (0, 1, 2):
        raise ValueError("capture_lead must be 0, 1 or 2")
    first = layers[max(1, g["depth"]-lead)][0]
    connect(outputs, g["output_invert"], (first, layers[-1][-1]), len(outputs))
    if any(uses[i] not in (1, 2) for layer in layers for i in layer):
        raise ValueError("each pair must drive one or two loads")
    return layers


def evaluate(g, word):
    """Return the value of each physical pair and the packed, decoded result."""
    bits = [word >> i & 1 for i in g.get("input_bits", g["inputs"])]
    for n in g["nodes"]:
        args = [bits[i] ^ inv for i, inv in zip(n["args"], n["invert"], strict=True)]
        op = n["op"]
        if op in ("sxor", "sxor3"):
            value = sum(args) % 2
        elif op == "smaj":
            value = int(sum(args) >= 2)
        elif op in ("sand", "sbuf"):
            value = int(all(args))
        else:
            raise ValueError(f"unknown operation {op}")
        bits.append(value)
    return bits, sum((bits[i] ^ inv) << bit for bit, (i, inv) in
                     enumerate(zip(g["outputs"], g["output_invert"], strict=True)))


def clock(leaves):
    """Split each bank over the minimum number of full-length timing chains."""
    chains = (max(2*len(leaves[0]), max(map(len, leaves))) + 63)//64
    lines, taps = [], []
    for k in range(chains):
        prefix = f"b{k}_"
        lines.append(spine(len(leaves), prefix=prefix, short=True))
        taps.append([f"{prefix}{level}" for level in range(len(leaves))])
        for level, bank in enumerate(leaves):
            group = bank[k*len(bank)//chains:(k+1)*len(bank)//chains]
            tap = taps[k][level]
            if group:
                tree, _ = distribute(tap, f"p{k}_{level}_", group, tx=level == 0, prune=True)
                lines.append(tree)
            else:
                # A tap with no consumers still sees the two pruned branch loads.
                lines.append(f"Cpadp{k}_{level}_empty {tap} 0 {2*BRANCH_FF:g}f")
    return lines, taps


def design(g, rows, corner="tt", *, period=None, step=None, padfree=True, folded=True, weak=False,
           high_ps=None, offset_ps=70, tail_cycles=5, selection=None):
    """Emit a logical deck for placement. Call layout() before simulation."""
    if weak and not folded:
        raise ValueError("select either Weak or Tight arithmetic")
    layers = levels(g)
    if selection is not None:
        from .fast import validate
        if weak or not folded or not padfree:
            raise ValueError("a FAST plan specifies its own logic libraries and unpadded trees")
        static, interfaces = validate(g, selection)
    else:
        static, interfaces = set(), {}
    if len(rows) < 2:
        raise ValueError("need at least two consecutive launches")
    width = g.get("input_bits", g["inputs"])[-1]+1
    for j, (word, expected) in enumerate(rows):
        if (type(word) is not int or type(expected) is not int or
                not 0 <= word < 1 << width or evaluate(g, word)[1] != expected):
            raise ValueError(f"input width or reference mismatch at launch {j}")
    if "input_bits" in g:
        from surfing.compile_tx2 import design as tx2
        return tx2(g, rows, corner, period=period, step=step, padfree=padfree,
                   folded=folded, weak=weak, high_ps=high_ps, offset_ps=offset_ps,
                   tail_cycles=tail_cycles, selection=selection)
    vdd, temp, _, default_step = CORNERS[corner]
    period = PERIOD_PS[corner] if period is None else period
    step = default_step if step is None else step
    if type(period) is not int or period < 240 or type(step) is not int or not 0 < step <= default_step:
        raise ValueError("invalid period or maximum time step")
    if high_ps is not None and (type(high_ps) is not int or not 30 < high_ps < period-30):
        raise ValueError("clock high and low widths must both exceed the 30 ps ramp")
    if type(offset_ps) is not int or abs(offset_ps)*2 >= period:
        raise ValueError("input ramp center must be within half a period of the root")
    if type(tail_cycles) is not int or tail_cycles < 5:
        raise ValueError("need at least five drain periods")
    words = [w for w, _ in rows]
    times = [200 + period*i for i in range(len(rows))]
    # Allow the read sweep through 4.5 periods. Deeper circuits also
    # need time for the last assist and data pulses to discharge.
    stop = times[-1] + max(tail_cycles*period, (10+2*g["depth"])*PERIOD_PS[corner]//6)
    src = dict(period_ps=period, rise_ps=times[0], stop_ps=stop, words=words)
    sources = stimuli(g["inputs"], words, times, period, vdd)
    if high_ps is not None:
        src["high_ps"] = high_ps
        sources[0] = source("clk", "clk 0", times, float(high_ps), [vdd]*len(words))
    # Reuse the tile's trapezoids, moving only the held data sources.
    shifts = [t + offset_ps + period//5 for t in times]
    sources[2:] = stimuli(g["inputs"], words, shifts, period, vdd)[2:]
    leaves = [[f"f{i}" for i in bank if i not in static] for bank in layers]
    clocks, taps = clock(leaves)
    rx = [pair(i, inv) for i, inv in zip(g["outputs"], g["output_invert"], strict=True)]
    q = [f"q{j}" for j in range(len(rx))]
    pins = dict(root="clk", spines=taps, leaves=leaves, q=q, outputs=rx,
                inputs=[rail(i) for i in g["inputs"]])
    profile = "weak" if weak or selection is not None else "folded" if folded else "tight"
    lines = ["Generated SKY130 surfing circuit", ".option scale=1u klu", f".temp {temp}",
             ".param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0",
             '.include "models.spice"', f'.include "{profile}.spice"', '.include "narrow.spice"',
             f"Vdd vdd 0 {vdd}", *sources, *clocks]
    if static:
        lines.insert(lines.index('.include "narrow.spice"'), '.include "static.spice"')
    for i in g["inputs"]:
        lines.append(f"Xtx{i} d{i} f{i} t{i} n{i} vdd surf_tx")
    for n in g["nodes"]:
        i = n["id"]
        args = " ".join(pin for a, inv in zip(n["args"], n["invert"], strict=True)
                        for pin in pair(a, inv))
        if i in static:
            lines.append(f"Xg{i} {args} t{i} n{i} vdd {n['op']}_static")
        else:
            lines.append(f"Xg{i} {args} f{i} t{i} n{i} vdd {n['op']}")
    for j, (one, zero) in enumerate(rx):
        lines.extend([f"Xrx{j} {one} {zero} clear q{j} vdd surf_rx", f"Cq{j} q{j} 0 6f"])
    saves = ["clk", *q, *(p for bank in taps for p in bank), *(f"d{i}" for i in g["inputs"])]
    outputs = set(g["outputs"])
    for layer in layers:
        for i in layer:
            cap = 3 if i in outputs else 1
            lines.extend(f"Cwire{pin} {pin} 0 {cap}f" for pin in rail(i))
            saves.extend(rail(i))
            if i not in static:
                saves.append(f"f{i}")
    for i in range(0, len(saves), 24):
        lines.append(".save " + " ".join(f"v({p})" for p in saves[i:i+24]))
    lines.extend([".save i(vdd)", ".control", "set num_threads=1", ".endc",
                  f".tran {step}p {stop}p 0 {step}p", ".end", ""])
    if padfree:
        lines = [line for block in lines for line in block.split("\n") if not line.startswith("Cpad")]
    deck = "\n".join(lines)
    kinds = generated_controls(deck, connectivity(deck, interfaces=interfaces), LADDER)
    attrs = {}
    if selection is not None:
        profile = "fast"
        attrs = dict(selection=dict(selection), interfaces=interfaces)
    return dict(name=g["name"], profile=profile, padfree=padfree, graph=g, pins=pins,
                source=src, step_ps=step, corner=corner,
                supply_v=vdd, temperature_c=temp, expected=[y for _, y in rows], deck=deck,
                groups=[[i] for i in g["inputs"]], data_offset_ps=offset_ps, physical_kinds=kinds, **attrs)


def profile_options(parser):
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--weak", action="store_true", help="use Weak arithmetic with Narrow controls")
    group.add_argument("--tight", action="store_true", help="use Tight arithmetic with Narrow controls")


def library(family, names):
    """Verify the drawn macro geometry and extracted SPICE for a compiled profile."""
    roots = {"weak": AUTO.parent/"boost_power", "folded": AUTO.parent/"cell_shrink",
             "tight": AUTO, "narrow": AUTO}
    if family not in roots:
        raise ValueError(f"unknown compiled cell family {family}")
    return check_library(roots[family]/f"{family}.lef", names)


def check_profiles(graph, profile, hashes):
    """Bind both libraries and the width ladder to the routed design."""
    if (graph.get("profile") != profile or graph.get("control_profile") != "narrow"
            or graph.get("ladder") != LADDER
            or graph.get("dense_spice_sha256") != hashes[profile]
            or graph.get("narrow_spice_sha256") != hashes["narrow"]):
        raise ValueError("route arithmetic or control library differs")


def libraries(d):
    """Return the checked LEFs and the masters used from each library."""
    if d["profile"] == "fast":
        from .fast import libraries as selected
        return selected(d)
    cells = set(d["physical_kinds"].values())
    logic = cells.intersection(ARITY)
    return [(library(d["profile"], logic), logic),
            (library("narrow", cells - logic), cells - logic)]


def layout(d, route=None, *, placement=None):
    """Bind the emitted circuit to a matching placement estimate or routed SPEF."""
    if placement is not None and route is not None:
        raise ValueError("choose one wire model")
    kinds = d["physical_kinds"]
    files, macros, hashes = {}, {}, {}
    for lef, names in libraries(d):
        spice = lef.with_suffix(".spice")
        files[spice.name] = shared(spice.read_text())
        hashes[lef.stem] = sha256(spice.read_bytes()).hexdigest()
        macros.update({k: macro_text(lef.read_text(), k) for k in names})
    if placement is None and route is None:
        d = dict(d, annotation=dict(ideal=True), roots=["clk"])
    else:
        if placement is not None:
            from surfing.compile_rc import predict_layout
            from surfing.compile_route.place import read
            from surfing.estimated_wire.run import annotate as estimate
            placed = read(placement)
            g = placed.graph
            circuit = connectivity(d["deck"], interfaces=d.get("interfaces"))
            if any(g[k] != circuit[k] for k in ("cells", "ports", "branches", "nets")):
                raise ValueError("placement differs from compiled circuit")
            d = estimate(d, g, predict_layout(placed))
            d["annotation"].update(model="placement",
                                   placement_sha256=sha256((placement/"placement.tcl").read_bytes()).hexdigest())
        else:
            d = annotate(d, route, coupled=True)
            g = json.loads((route/"graph.json").read_text())
        lef = ((placement or route)/"cells.lef").read_text()
        if d["profile"] == "fast":
            from .fast import check_route
            check_route(g, d)
        else:
            check_profiles(g, d["profile"], hashes)
        if g["physical_kinds"] != kinds or any(macro_text(lef, k) != v for k, v in macros.items()):
            raise ValueError("route cell assignments or geometry differ")
        names = pin_names(g)
        roots = [names[p] for p, direction in g["nets"]["clk"].items() if direction == "input"]
        saves = ".save " + " ".join(f"v({pin})" for pin in roots)
        d = dict(d, roots=roots, deck=d["deck"].replace(".control\n", saves+"\n.control\n"))
    lines = []
    for line in d["deck"].splitlines():
        if line.startswith("X"):
            name = line.split()[0].lower()
            line = line.split(" vdd ")[0] + " vdd " + kinds[name]
        lines.append(line)
    return dict(d, deck="\n".join(lines)+"\n", cell_files=files, libs=[])


def graph_hash(g):
    return sha256(json.dumps(g, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def metadata(d):
    meta = {k: d[k] for k in ("name", "source", "expected", "step_ps", "corner", "supply_v",
                              "temperature_c", "pins", "data_offset_ps", "annotation", "profile", "padfree")}
    if "input_bits" in d["graph"]:
        meta.update(groups=d["groups"], tx_bits=d["tx_bits"])
    if "selection" in d:
        meta["selection"] = {str(i): mode for i, mode in sorted(d["selection"].items())}
    return dict(meta, graph_sha256=graph_hash(d["graph"]), deck_sha256=sha256(d["deck"].encode()).hexdigest())
