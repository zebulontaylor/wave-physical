"""Compare explicit capacitances in two extractions of the pad-free dot."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from hashlib import sha256
import json
import math
from pathlib import Path
from statistics import mean
import sys

HERE = Path(__file__).resolve().parent
SURF = HERE.parent
BUILD = SURF.parent / "build/surfing"
sys.path.insert(0, str(SURF.parent))

from surfing.compact_rc.loads import nominal
from surfing.extracted.network import pin_names
from surfing.padfree.run import dot_design, unload
from surfing.pre_rc import estimate, guide
from surfing.wires.report import digest

RAILS = {"vdd", "0"}


def ff(token):
    """Read the explicit suffixes used by Magic and the SPEF translator."""
    if not token or token[-1] not in "fp":
        raise ValueError(f"expected f or p suffix on {token}")
    value = float(token[:-1]) * (1000 if token[-1] == "p" else 1)
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"invalid capacitance {token}")
    return value


def bind_wires(graph, deck):
    """Collapse each resistor-connected component onto its graph net for counting."""
    names = pin_names(graph)
    owners = {names[p]: n for n, pins in graph["nets"].items() for p in pins}
    edges = defaultdict(set)
    wire, loads = [], {}
    for line in deck.splitlines()[1:]:
        if not line.startswith(("R", "C")):
            continue
        card, a, b, value = line.split()
        if card.startswith("Rrc") and float(value) > 0:
            edges[a].add(b)
            edges[b].add(a)
        elif card.startswith("Crc"):
            wire.append((a, b, ff(value)))
        elif card.startswith("Cq") and b == "0" and a not in loads:
            loads[a] = ff(value)
        else:
            raise ValueError(f"unexpected element {line}")
    if loads != {f"q{i}":6 for i in range(10)}:
        raise ValueError("unexpected external Q loads")
    pending = list(owners)
    while pending:
        pin = pending.pop()
        for other in edges.get(pin, ()):
            if other not in owners:
                owners[other] = owners[pin]
                pending.append(other)
            elif owners[other] != owners[pin]:
                raise ValueError(f"resistor shorts two nets at {pin}")
    if edges.keys()-owners.keys():
        raise ValueError("orphaned resistor network")
    owners.update({"0":"0", "vdd":"vdd"})
    return owners, [(owners[a], owners[b], v) for a, b, v in wire]


def expand_cells(graph, design, owners):
    """Bind ports of the exact cell library used by the coupled transient."""
    library = {}
    for text in design["cell_files"].values():
        for row in text.lower().splitlines():
            tokens = row.split()
            if tokens[0] == ".subckt":
                _, name, *ports = tokens
                body = []
                if name in library:
                    raise ValueError(f"duplicate master {name}")
                library[name] = (ports, body)
            elif tokens[0] != ".ends":
                body.append(tokens)
    used = set()
    for line in design["deck"].lower().splitlines():
        if not line.startswith("x"):
            continue
        cell, *pins, kind = line.split()
        if cell in used or graph["physical_kinds"][cell] != kind:
            raise ValueError(f"wrong physical master on {cell}")
        used.add(cell)
        ports, body = library[kind]
        bindings = {port:owners[pin] for port, pin in zip(ports, pins, strict=True)}
        if bindings != {**graph["cells"][cell][1], "vdd":"vdd"}:
            raise ValueError(f"terminal binding mismatch on {cell}")
        bindings["0"] = "0"
        for tokens in body:
            cut = 3 if tokens[0].startswith("c") else 5
            yield [tokens[0], *(bindings.get(p, cell+"_"+p) for p in tokens[1:cut]), *tokens[cut:]]
    if used != graph["cells"].keys():
        raise ValueError("missing generated cell instances")


def parse_cards(cards):
    """Preserve explicit capacitors. Compare MOS dimensions separately."""
    caps, devices = [], Counter()
    for card in cards:
        if card[0].startswith("c"):
            _, a, b, v = card
            caps.append((a, b, ff(v)))
        elif card[0].startswith("m"):
            _, d, g, s, b, model, *params = card
            p = dict(kv.split("=") for kv in params)
            diff = tuple(sorted((node, float(p["a"+suffix]), float(p["p"+suffix]))
                                for node, suffix in ((s, "s"), (d, "d"))))
            devices[model, float(p["l"]), float(p["w"]), g, b, diff] += 1
        else:
            raise ValueError(f"unsupported device {card[0]}")
    return caps, devices


def sources(top):
    evidence = {"padfree": "padfree/evidence/routed_tt640.json",
                "folded": "folded_rc/evidence/routed_tt640.json",
                "pack134": "pack_rows/evidence/tt640.json"}
    return (SURF/evidence[top], SURF/f"assembly/{top}_export.json", SURF/f"assembly/{top}.json")


def distributed(route, trial="tt640"):
    """Use the same coupled builder as the corresponding physical reference."""
    if route.name == "dot4_folded":
        from surfing.folded_rc.run import prepare
        if trial == "challenge":
            from surfing.folded_rc.run import replace_words
            from surfing.rc_crosscheck.challenge import PERIOD, READ, words
            return replace_words(prepare(route, period=PERIOD, read=READ), words())
        if trial in ("tt680", "carry680"):
            return prepare(route, period=680, read=1960, stress=trial == "carry680")
        if trial != "tt640":
            raise ValueError(f"unknown folded trial {trial}")
        return prepare(route)
    if trial != "tt640":
        raise ValueError("only the folded route has other trials")
    return unload(dot_design(route, 640, 70, (), coupled=True, corner="tt"), False)


def load(top):
    route = BUILD / f"compact_route/dot4_{top}"
    flat = BUILD / f"assembly/{top}/flat.inc"
    evidence, export, assembly = (json.loads(p.read_text()) for p in sources(top))
    for name in ("routed.def", "cells.lef", "source.spice"):
        if digest(route/name) != assembly["sha256"][name]:
            raise ValueError(f"assembly and OpenROAD differ on {name}")
    if export["sha256"][f"{top}.spice"] != assembly["sha256"][f"{top}.spice"]:
        raise ValueError("export does not match the assembled Magic extraction")
    graph = json.loads((route/"graph.json").read_text())
    design = distributed(route)
    if (design["annotation"] != evidence["annotation"] or
            sha256(design["deck"].encode()).hexdigest() != evidence["deck_sha256"] or
            digest(route/"graph.json") != export["sha256"]["graph.json"] or
            digest(flat) != export["sha256"]["flat.inc"]):
        raise ValueError("changed transient or flat assembly")
    for name, data in design["cell_files"].items():
        if sha256(data.encode()).hexdigest() != evidence["includes_sha256"][name]:
            raise ValueError(f"changed cell include {name}")
    owners, wires = bind_wires(graph, design["deck"])
    cells, local = parse_cards(expand_cells(graph, design, owners))
    magic, whole = parse_cards(row.lower().split() for row in flat.read_text().splitlines())
    if local != whole:
        raise ValueError("MOS cards differ in dimensions, diffusion geometry or connectivity")
    return route, graph, wires, cells, magic, sum(local.values()), evidence, export


def incident(caps, nets):
    """Per logical net, count a full C to each of its neighbours."""
    out = {n:Counter() for n in nets}
    for a, b, value in caps:
        if a == b:
            raise ValueError(f"self-coupling on {a}")
        for node, other in ((a, b), (b, a)):
            if node in out:
                group = other if other in RAILS else "signal" if other in out else "internal"
                out[node][group] += value
    return out


def amounts(row):
    return dict(vss_ff=round(row["0"], 6), vdd_ff=round(row["vdd"], 6),
                signal_ff=round(row["signal"], 6), internal_ff=round(row["internal"], 6),
                incident_ff=round(row.total(), 6))


def inventory(caps, nets, entries):
    supplies = Counter()
    mutual = Counter()
    for a, b, v in caps:
        if a in RAILS and b in RAILS:
            supplies["rail_pair"] += v
        elif a in RAILS or b in RAILS:
            supplies["to_rail"] += v
        else:
            mutual["coupled"] += v
    return dict(cards=len(caps), rail_pair_ff=round(supplies["rail_pair"], 6),
                to_rail_ff=round(supplies["to_rail"], 6),
                mutual_once_ff=round(mutual["coupled"], 6),
                unique_total_ff=round(sum(v for a, b, v in caps), 6),
                graph_nets=amounts(sum((entries[n] for n in sorted(nets)), Counter())))


def pairs(caps, nets):
    grouped = Counter()
    for a, b, v in caps:
        if a in nets and b in nets:
            grouped[tuple(sorted((a, b)))] += v
    return grouped


def common(left, right):
    shared = left.keys() & right.keys()
    return dict(left=len(left), right=len(right), common=len(shared),
                left_on_common_ff=round(sum(left[k] for k in sorted(shared)), 6),
                right_on_common_ff=round(sum(right[k] for k in sorted(shared)), 6),
                left_only_ff=round(sum(left[k] for k in sorted(left.keys()-shared)), 6),
                right_only_ff=round(sum(right[k] for k in sorted(right.keys()-shared)), 6))


def neighbours(caps, net):
    partners = Counter()
    for a, b, v in caps:
        if a == net and b not in RAILS:
            partners[b] += v
        elif b == net and a not in RAILS:
            partners[a] += v
    return {k:round(v, 5) for k, v in partners.most_common(3)}


def check_annotation(wires, rc, annotation):
    """A mutual cap contributes once to each incident net, once to the deck."""
    if (rc.keys() != {n for n, row in wires.items() if row} or
            not annotation["coupled"]):
        raise ValueError("wire inventory mismatch or missing explicit coupling")
    for net, row in wires.items():
        if not row:
            continue
        for key, field in (("0", "ground_ff"), ("signal", "coupling_ff")):
            if not math.isclose(row[key], rc[net][field], abs_tol=1e-6):
                raise ValueError(f"mismatched {field} on {net}")
    for key, field, weight in (("0", "ground_ff", 1), ("signal", "coupling_ff", .5)):
        total = sum(r[key] for r in wires.values()) * weight
        if not math.isclose(total, annotation[field], rel_tol=0, abs_tol=1e-6):
            raise ValueError(f"wire total mismatch on {field}")


def forecast(route, graph, loaded, guide_file):
    legacy, _, _ = nominal((route/"source.spice").read_text(), graph)
    predictions = {"schematic": {n:legacy[n] for n in loaded}}
    for name, engine in (("placement", estimate), ("guide", guide)):
        for variant, model in (("raw", None), ("fit", engine.DEFAULT)):
            options = {"guide":guide_file} if engine is guide else {}
            rc = engine.predict(route, model=model, **options)["rc"]
            if rc.keys() != loaded:
                raise ValueError(f"forecast coverage mismatch on {name}")
            predictions[name+"_"+variant] = {n:r["cap_ff"] for n, r in rc.items()}
    return predictions


def report(watch=(), top="padfree"):
    route, graph, wires, cells, magic, mos_count, reference, export = load(top)
    nets = graph["nets"]
    loaded = {n for n, pins in nets.items() if len(pins) > 1}
    rc = json.loads((route/"rc.json").read_text())
    data = {"isolated_cells":cells, "openrcx":wires, "composed":cells+wires, "flat":magic}
    rows = {k:incident(caps, nets) for k, caps in data.items()}
    check_annotation(rows["openrcx"], rc, reference["annotation"])
    stats = {k:inventory(data[k], nets, row) for k, row in rows.items()}
    if (mos_count != export["cards"]["mos"] or
            stats["flat"]["mutual_once_ff"] != export["capacitance_ff"]["coupling"] or
            round(stats["flat"]["rail_pair_ff"]+stats["flat"]["to_rail_ff"], 6)
            != export["capacitance_ff"]["supply"]):
        raise ValueError("flat card totals differ from the checked assembly")
    coupling = {k:pairs(caps, nets) for k, caps in data.items()}
    groups = defaultdict(list)
    for net, row in estimate.predict(route)["rc"].items():
        groups[row["class"]].append(net)
    # The folded route imports a repaired guide before detailed routing.
    guide_file = "imported.guide" if top == "folded" else "route.guide"
    predicted = forecast(route, graph, loaded, guide_file)
    delta = {n:rows["flat"][n].total()-rows["composed"][n].total() for n in nets}

    def compare(names):
        names = sorted(names)
        worst = max(names, key=lambda n:abs(delta[n]))
        result = dict(count=len(names), flat_higher=sum(delta[n] > 0 for n in names),
                      mean_ff={k:round(mean(row[n].total() for n in names), 5)
                               for k, row in rows.items()},
                      mae_ff=round(mean(abs(delta[n]) for n in names), 5),
                      worst_net=worst, flat_minus_composed_ff=round(delta[worst], 5))
        # The forecasts are wire-only. Hold the isolated cell parasitics fixed.
        for k in ("composed", "flat"):
            result["mae_to_"+k+"_ff"] = {
                model:round(mean(abs(estimate_ff[n]+rows["isolated_cells"][n].total()
                                     -rows[k][n].total()) for n in names), 5)
                for model, estimate_ff in predicted.items()}
        return result

    timings = [n for k in ("ladder","tap","branch","leaf") for n in groups[k]]
    examples = {max(ns, key=lambda n:abs(delta[n])) for ns in groups.values()}
    examples.update(sorted(timings, key=lambda n:-abs(delta[n]))[:5])
    examples.add("p0_2_l1")
    if top == "pack134":
        examples.update(("n139", "t139"))
    if top == "folded":
        examples.update(("n216", "t216", "n92", "p0_4_l0", "p0_1_l5"))
    if watch:
        examples = set(watch)
        if examples - nets.keys():
            raise ValueError(f"unknown graph nets {sorted(examples - nets.keys())}")
    detail = {}
    for n in sorted(examples):
        item = {k:amounts(row[n]) for k, row in rows.items()}
        item["dominant_coupling_ff"] = {k:neighbours(data[k],n) for k in ("composed", "flat")}
        item["predicted_wire_ff"] = {k:round(m.get(n, 0.), 6) for k, m in predicted.items()}
        detail[n] = item

    return dict(sha256={f:digest(route/f) for f in
                        ("graph.json","placed.def","cells.lef",guide_file,"routed.def",
                         "routed.spef","source.spice","rc.json")},
                references={p.name:digest(p) for p in
                            (*sources(top), estimate.DEFAULT, guide.DEFAULT)},
                matched_mos=mos_count, graph_nets=len(nets),
                unloaded=sorted(nets.keys()-loaded), excluded_q_load_ff=60, inventory=stats,
                pair_overlap=dict(cells_vs_wires=common(coupling["isolated_cells"],coupling["openrcx"]),
                                  composed_vs_flat=common(coupling["composed"],coupling["flat"])),
                loaded=compare(loaded), timing=compare(timings),
                classes={k:compare(ns) for k, ns in sorted(groups.items())}, examples=detail)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--net", action="append", help="print one graph net, repeatable")
    core = parser.add_mutually_exclusive_group()
    core.add_argument("--packed", action="store_const", const="pack134", dest="top",
                      help="compare the 134 µm core")
    core.add_argument("--folded", action="store_const", const="folded", dest="top",
                      help="compare the folded arithmetic cells")
    args = parser.parse_args()
    result = report(args.net, top=args.top or "padfree")
    print(json.dumps(result["examples"] if args.net else result, indent=2, allow_nan=False))
