"""Bind scheduled arithmetic to measured data and support cells."""

from collections import Counter
from hashlib import sha256
import json

from surfing.compact.design import prune, run, shorten
from surfing.compact_route import audit, route
from surfing.factor_graph.plan import VARIANTS, certify, schedule
from surfing.padfree.route import remove_pads
from surfing.wires import build
from surfing.wires.report import digest


def circuit(variant, *, carry=False, corner="tt"):
    plan = VARIANTS[variant]
    # Preserve the routed cut2 wire IDs even where equivalent relay chains
    # would otherwise have a different order within a tap.
    g = shorten(run.build("dot4", "fused")) if variant == "cut2" else schedule(plan)
    proof = certify(g)
    burst = run.analog("dot4")
    words = [*burst, burst[-1]]
    if carry:
        words = [0, 0xffffffff] + [0x14ff1fff, 0x24ff1fff]*2
    d = prune(run.design("dot4", graph_obj=g, corner=corner, period=480, wn=1.15,
                         spine_builder=run.tapered, by_output=True, words=words, energy=True))
    if not plan.pads:
        d["deck"] = remove_pads(d["deck"])
    gr = build.connectivity(d["deck"])
    ladder = list(plan.ladder)
    masters = route.generated_controls(d["deck"], gr, ladder)
    d["generated"] = dict(masters=masters, ladder=ladder, libraries=["narrow"])
    counts = Counter(masters.values())
    data = set(route.DATA)
    controls = {k for k in counts if k not in data and not k.startswith("pad")}
    widths = {k: gr["widths"][k] for k in counts if k.startswith("pad")}
    drawn = route.check_drawn(plan.profile)
    support = route.check_library(route.AUTO/"narrow.lef", controls)
    for lef, names in ((drawn, data), (support, controls)):
        build.read_macros(lef.read_text(), widths, names)
    area = audit.components(counts, widths)
    gr.update(design="dot4", topology=variant, profile=plan.profile, control_profile="narrow",
              by_output=d["by_output"], wn=d["wn"], tapered=d["tapered"],
              deck_sha256=sha256(d["deck"].encode()).hexdigest(),
              dense_spice_sha256=digest(drawn.with_suffix(".spice")),
              narrow_spice_sha256=digest(route.AUTO/"narrow.spice"),
              ladder=ladder, physical_kinds=masters)
    summary = dict(counts=counts, widths=widths, occupied_um2=area,
                   cell_area_um2=round(sum(area.values()), 4), ladder=ladder, **proof,
                   graph_sha256=run.graph_hash(g), deck_sha256=gr["deck_sha256"])
    return d, gr, summary


def inventory():
    return {key: circuit(key)[2] for key in VARIANTS}


if __name__ == "__main__":
    print(json.dumps(inventory(), indent=2, sort_keys=True))
