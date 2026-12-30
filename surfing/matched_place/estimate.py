"""Compare the frozen candidate to the source placement with no routed inputs."""

from collections import Counter
import json

from surfing.grouping.group import Placement
from surfing.pre_rc.estimate import DEFAULT, predict
from surfing.wires.report import digest, distribution
from .place import objectives
from .preview import PREVIEW
from .profile import BASE, HERE


TARGETS = ("p0_2_l1", "p0_1_l5", "p0_4_l1", "n187", "t187", "n140", "t140")


def loading(rc):
    """Compare timing groups separately from true and false data rails."""
    cap = {n: row["cap_ff"] for n, row in rc.items()}
    pairs = [k for k in cap if k.startswith("t")]
    return dict(loaded_ff=round(sum(cap.values()), 5),
                leaf_ff=distribution(c for n, c in cap.items() if n.startswith("p0_") and "_l" in n),
                branch_ff=distribution(c for n, c in cap.items() if n.startswith("p0_") and "_b" in n),
                data_ff=distribution(c for n, c in cap.items() if n[0] in "tn"),
                data_pair_abs_diff_ff=distribution(abs(cap[n]-cap["n"+n[1:]]) for n in pairs),
                targets={n: {k: round(v, 5) for k, v in rc[n].items() if isinstance(v, (int, float))}
                         for n in TARGETS})


def phase(graph, before, after):
    """Apply the same ps/fF proxy as the search, without using candidate traces."""
    reference = json.loads((HERE/"reference.json").read_text())
    errors = []
    for role, _, residual, names in objectives(graph, reference):
        if role == 3:
            dt, dn, src, dst = [after[k]["cap_ff"] - before[k]["cap_ff"] for k in names]
            errors.append(abs(residual+1.25*(dt+dn)+1.5*(src-dst)))
    return distribution(errors)


def density(layout):
    bins = Counter()
    left, bottom, _, count, step = layout.rows[0]
    for k, (x, y, _) in layout.instances.items():
        start = (x-int(left))//int(step)
        length = layout.lef[layout.kind(k)][0]//int(step)
        for s in range(start, start+length):
            bins[s//42, (y-int(bottom))//21760] += 1
    return distribution(bins[x//42, y//4]/(min(42, int(count)-x)*min(4, len(layout.rows)-y))
                        for x in range(0, int(count), 42) for y in range(0, len(layout.rows), 4))


def plan():
    source, target = Placement(BASE), Placement(PREVIEW)
    stats = dict(placement_tcl_sha256=digest(PREVIEW/"placement.tcl"),
                 model_sha256=digest(DEFAULT), reference_sha256=digest(HERE/"reference.json"),
                 graph_sha256=digest(PREVIEW/"graph.json"),
                 source_area_um2=source.graph["cell_area_um2"],
                 changed_instances=Counter(source.kind(k) for k, v in source.instances.items()
                                           if v != target.instances[k]),
                 density=dict(tight=density(source), matched=density(target)))
    for label, model in (("inset_fit", DEFAULT), ("raw", None)):
        a, b = [predict(folder, model)["rc"] for folder in (BASE, PREVIEW)]
        stats[label] = dict(tight=loading(a), matched=loading(b),
                            baseline_abs_residual_ps=phase(source.graph, a, a),
                            projected_abs_residual_ps=phase(source.graph, a, b))
    return stats


if __name__ == "__main__":
    print(json.dumps(plan(), indent=2, allow_nan=False, sort_keys=True))
