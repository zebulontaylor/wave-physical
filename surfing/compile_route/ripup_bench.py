"""Compare the two guide policies against one frozen pre-route capacity snapshot."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from math import fsum
from pathlib import Path
import re

from surfing.compile_route import ripup, ripup_batch
from surfing.compile_route.ripup import Solver, digest, grid, guides, PathTree
from surfing.wires.report import group


CORE = ("data", "branch", "leaf", "spine", "tap", "stretch")


def summarize(families):
    rows = [families[k] for k in CORE if k in families]
    return dict(nets=sum(x["nets"] for x in rows), peak_ff=max(x["peak_ff"] for x in rows),
                fitted_peak_ff=max(x["fitted_peak_ff"] for x in rows),
                over_50_ff=sum(x["over_50_ff"] for x in rows),
                total_ff=round(fsum(x["total_ff"] for x in rows),6))


def extra(path):
    graph = json.loads((path/"graph.json").read_text())
    layout = (grid.CorePins(path,graph) if graph.get("topology")=="compiled_registered"
              else grid.placement(path))
    macros = dict(re.findall(r"^MACRO (\w+)\s+(.*?)^END \1$", (path/"cells.lef").read_text(),
                             re.S | re.M))
    pitch, free = grid.capacity((path/"capacity.tsv").read_text())
    routes = grid.parse((path/"route.guide").read_text())
    engine = Solver(layout,routes,pitch,free,grid.die_size(path),macros)
    active = sorted(engine.terminals,key=lambda n:(-engine.trees[n].cap_ff,n))
    options, rounds = {}, []
    for size in (96,64,112,32):
        order = active[:size]
        if size == 112:
            order.reverse()
        stats = []
        for n,t in ripup_batch.Region(engine,order).candidates(engine,order,stats):
            options[n,t.edges] = (n,t)
        rounds.append(len(stats))
    selected,status = ripup_batch.select(engine,list(options.values()))
    for n,t in selected:
        engine.set_tree(n,t)
    edits = engine.check()
    for n in edits:
        routes[n] = engine.trees[n].boxes(pitch,engine.die)
    return routes,dict(changed=edits,options=len(options),rounds=rounds,status=status,
                       final=engine.distribution(engine.trees))


def compare(path, *, exhaustive=False):
    prior = grid.parse((path/"route.guide").read_text())
    direct,base = ripup.solve(path)
    batch,advanced = ripup_batch.solve(path)
    sources = {p.name:digest(p) for p in (Path(ripup.__file__),Path(ripup_batch.__file__),
                                          Path(ripup.__file__).with_name("ripup_fit.json"))}
    if base["sha256"]!=advanced["sha256"] or base["prior"]!=advanced["prior"]:
        raise ValueError("comparison needs a common placement and guide grid")
    paths = dict(original=(prior,dict(changed={},final=base["prior"])),
                 local=(direct,base),batch=(batch,advanced))
    if exhaustive:
        paths["wide"] = extra(path)
    pitch, free = grid.capacity((path/"capacity.tsv").read_text())
    die = grid.die_size(path)
    trees, info = {}, {}
    for role,(routes,record) in paths.items():
        loaded = {n:PathTree.make(*grid.expand(boxes,pitch,die),pitch) for n,boxes in routes.items()}
        trees[role] = loaded
        remain = free.copy()
        for n,tree in loaded.items():
            old = trees["original"][n]
            for e in old.edges-tree.edges:
                remain[e] = remain.get(e,0)+1
            for e in tree.edges-old.edges:
                remain[e] = remain.get(e,0)-1
        if min(remain.values())<0:
            raise ValueError("unfunded track claim in saved candidate")
        fam = record["final"]
        hot = sorted(n for n,t in loaded.items() if group(n) in CORE and t.cap_ff>50)
        item = dict(core=summarize(fam), families={k:fam[k] for k in CORE if k in fam},
                    total_nets=len(loaded),changes=len(record["changed"]),over_50=hot,
                    over_50_if_10pct_high=sum(t.cap_ff*1.1>50 for n,t in loaded.items() if group(n) in CORE),
                    minimum_spare=min(remain.values()),
                    global_guide_sha256=sha256(grid.serialize(routes).encode()).hexdigest())
        if role!="original":
            item["migrated"] = sorted(set(hot)-set(info["original"]["over_50"]))
        if "status" in record:
            item.update(status=record["status"], options=record["options"],
                        rounds=record.get("rounds",[len(record.get("overflow_by_round",[])),
                                                    len(record.get("retry_overflow",[]))]))
        info[role] = item
    witnesses = sorted({n for row in info.values() for n in row["over_50"]} |
                       {item["peak"] for row in info.values() for item in row["families"].values()})
    return dict(input_sha256=base["sha256"],solver_sha256=sources,scipy=advanced["scipy"],
                policies=info, witness_ff={n:{role:t[n].cap_ff for role,t in trees.items()}
                                           for n in witnesses})


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("path",type=Path)
    parser.add_argument("--wide",action="store_true",help="also negotiate four independent path pools")
    args = parser.parse_args()
    print(json.dumps(compare(args.path,exhaustive=args.wide),indent=2,allow_nan=False))
