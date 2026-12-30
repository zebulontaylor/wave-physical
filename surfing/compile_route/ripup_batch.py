"""Choose many interacting signal trees under a shared track budget."""

from argparse import ArgumentParser
from collections import Counter
import heapq
import json
from pathlib import Path
from random import Random
import re
import shutil
import warnings

import numpy as np
import scipy
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import csc_matrix

from surfing.compile_route import ripup
from surfing.compile_route.ripup import PathTree, Solver, digest, grid, guides


BATCH = 96
ROUNDS = 40
NODES = 300
LIMIT_FF = 50.


class Region:
    """Temporarily release a bounded set of routes. Leave every other track fixed."""

    def __init__(self, solver, active):
        free = Counter(solver.free)
        for n in active:
            free.update(solver.trees[n].edges)
        self.edges = sorted(e for e in free if free[e] > 0)
        ids = {e:i for i,e in enumerate(self.edges)}
        self.capacity = [free[e] for e in self.edges]
        # Numbering in coordinate order preserves Dijkstra tie breaking.
        self.nodes = sorted(solver.adj)
        index = {v:i for i,v in enumerate(self.nodes)}
        self.pins = {n:(index[root], {index[p] for p in ends})
                     for n in active for root, ends in [solver.terminals[n]]}
        self.adj = [[(index[q],ids.get(e,-1),w) for q,e,w in solver.adj[p]
                     if e is None or e in ids] for p in self.nodes]
        self.pitch = solver.pitch

    def route(self, name, prices):
        root, pins = self.pins[name]
        points, edges = {root},set()
        while pins-points:
            cost = [10**12]*len(self.nodes)
            prev = [None]*len(self.nodes)
            queue = [(0,p) for p in sorted(points)]
            for p in points:
                cost[p] = 0
            while queue:
                c,p = heapq.heappop(queue)
                if cost[p] != c:
                    continue
                if p in pins and p not in points:
                    break
                for q,e,w in self.adj[p]:
                    # Vias have a fixed cost and no planar track constraint.
                    alt = c+w+(prices[e] if e >= 0 else 0)
                    if alt < cost[q]:
                        prev[q],cost[q] = (p,e),alt
                        heapq.heappush(queue,(alt,q))
            else:
                return None
            while p not in points:
                points.add(p)
                p,e = prev[p]
                if e >= 0:
                    edges.add(e)
        return points, edges

    def candidates(self, solver, active, stats):
        order = active.copy()
        rng = Random(0)
        used = {}
        names = set()
        occ = [0]*len(self.edges)
        history = [0]*len(self.edges)
        for step in range(ROUNDS):
            cost = 15+min(step,15)*2
            def weight(e):
                return history[e]+cost*max(0,occ[e]+1-self.capacity[e])
            prices = [weight(e) for e in range(len(self.edges))]
            if step:
                rng.shuffle(order)
            for n in order:
                if n in used:
                    if step > 1 and step%8 and all(occ[e]<=self.capacity[e] for e in used[n]):
                        continue
                    for e in used[n]:
                        occ[e] -= 1
                        prices[e] = weight(e)
                route = self.route(n, prices)
                if route is None:
                    # Keep all originals available to the final integer program.
                    return
                points,edges = route
                for e in edges:
                    occ[e] += 1
                    prices[e] = weight(e)
                used[n] = edges
                key = (n,frozenset(edges))
                if key not in names:
                    names.add(key)
                    t = PathTree.make({self.nodes[p] for p in points},
                                      {self.edges[e] for e in edges},self.pitch)
                    if t.edges != solver.trees[n].edges:
                        yield n,t
            overflow = 0
            for e,count in enumerate(occ):
                excess = max(0,count-self.capacity[e])
                history[e] += excess*20
                overflow += excess
            stats.append(overflow)
            if not overflow:
                return


def score(solver,n,t):
    """Favor long-route relief under both wire estimates and avoid new threshold crossings."""
    fit = solver.forecast(n,t)
    return round(100*(2*t.cap_ff+fit+.4*t.via_count+max(t.cap_ff-30,0)**2+
                      max(fit-30,0)**2+200*(t.cap_ff>LIMIT_FF)+200*(fit>LIMIT_FF)))


def select(solver, candidates):
    """With no selected binary variables, all input guides and capacities survive."""
    costs, ub, ix, columns = [], [], {}, []
    def row(key,limit):
        if key not in ix:
            ix[key] = len(ub)
            ub.append(limit)
        return ix[key]
    options = []
    for n,t in candidates:
        old = solver.trees[n]
        cap = solver.forecast(n,t)
        oldcap = solver.forecast(n,old)
        peak = solver.ceilings[solver.family[n]]
        if (t.cap_ff > peak["peak_ff"] or cap > peak["fitted_peak_ff"] or
                t.via_count > old.via_count+24):
            continue
        coeff = {row(("net",n),1):1,
                 row("total",0):round((t.cap_ff-old.cap_ff)*1e6),
                 row("forecast",0):round((cap-oldcap)*1e6),
                 row("flags",0):int(t.cap_ff>LIMIT_FF)-int(old.cap_ff>LIMIT_FF),
                 row("fit_flags",0):int(cap>LIMIT_FF)-int(oldcap>LIMIT_FF),
                 row("vias",0):t.via_count-old.via_count-2}
        for edge in sorted(t.edges^old.edges):
            coeff[row(edge,solver.free.get(edge,0))] = 1 if edge in t.edges else -1
        peer = solver.peers.get(n)
        if peer in solver.trees:
            a,b = sorted((n,peer))
            initial = solver.trees[a].cap_ff-solver.trees[b].cap_ff
            for sign in (1,-1):
                bound = round((solver.max_imbalance-sign*initial)*1e6)
                coeff[row(("pair",a,sign),bound)] = round(
                    sign*(1 if n==a else -1)*(t.cap_ff-old.cap_ff)*1e6)
        moved = int(t.cap_ff>LIMIT_FF>=old.cap_ff)
        costs.append(score(solver,n,t)-score(solver,n,old)+500+50000*moved)
        columns.append(coeff)
        options.append((n,t))
    if not options:
        return [],"no_candidates"
    parts = [(i,j,v) for j,col in enumerate(columns) for i,v in col.items() if v]
    i,j,v = zip(*parts)
    matrix = csc_matrix((v,(i,j)),shape=(len(ub),len(options)))
    # SciPy forwards these HiGHS controls. Keep work independent of host speed.
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore",message="Unrecognized options detected.*",category=RuntimeWarning)
        result = milp(np.asarray(costs),integrality=1,bounds=Bounds(0,1),
                      constraints=LinearConstraint(matrix,ub=ub),
                      options=dict(threads=1,random_seed=0,node_limit=NODES,mip_rel_gap=0.))
    if result.x is None or result.status not in (0,1):
        return [],"no_solution"
    flags = np.rint(result.x)
    if (np.any(abs(result.x-flags)>1e-6) or np.any(matrix@flags>ub)
            or np.dot(costs,flags)>=0):
        return [],"no_improvement"
    return [pair for bit,pair in zip(flags,options,strict=True) if bit],(
        "optimal_in_pool" if result.status==0 else "bounded_incumbent")


def solve(path):
    raw = (path/"route.guide").read_text()
    routes = grid.parse(raw)
    if grid.serialize(routes) != raw:
        raise ValueError("guide parse did not round trip")
    graph = json.loads((path/"graph.json").read_text())
    layout = (grid.CorePins(path,graph) if graph.get("topology")=="compiled_registered"
              else grid.placement(path))
    macros = dict(re.findall(r"^MACRO (\w+)\s+(.*?)^END \1$", (path/"cells.lef").read_text(),
                             re.S | re.M))
    pitch, free = grid.capacity((path/"capacity.tsv").read_text())
    die = grid.die_size(path)
    engine = Solver(layout,routes,pitch,free,die,macros)
    order = sorted(engine.terminals,key=lambda n:(-engine.trees[n].cap_ff,n))[:BATCH]
    history, options = [], []
    if order and engine.trees[order[0]].cap_ff>=25:
        pool = Region(engine,order)
        options = list(pool.candidates(engine,order,history))
    selected,status = select(engine,options)
    retry = []
    if len(order)>BATCH//3 and any(t.cap_ff>LIMIT_FF>=engine.trees[n].cap_ff for n,t in selected):
        # Negotiating just the most loaded third keeps the other routes as
        # fixed obstacles. Retain both sets of trees for joint selection.
        smaller = order[:BATCH//3]
        pool = Region(engine,smaller)
        options.extend(pool.candidates(engine,smaller,retry))
        options = list({(n,t.edges):(n,t) for n,t in options}.values())
        selected,status = select(engine,options)
    for n,t in selected:
        engine.set_tree(n,t)
    commits = engine.check()
    revised = routes.copy()
    for n in commits:
        revised[n] = engine.trees[n].boxes(pitch,die)
    record = dict(nets=len(routes), eligible=len(engine.terminals), examined=order,
                  overflow_by_round=history, retry_overflow=retry, options=len(options), status=status,
                  new_over_limit=sorted(n for n,t in selected if t.cap_ff>LIMIT_FF>=engine.original[n].cap_ff),
                  changed=commits, scipy=scipy.__version__, node_limit=NODES,
                  prior=engine.distribution(engine.original), final=engine.distribution(engine.trees),
                  pitch_nm=pitch, sha256={f:digest(path/f) for f in guides.FILES})
    return revised,record


def install(path,script):
    script = ripup.install(path,script)
    shutil.copyfile(Path(__file__),path/"ripup_batch.py")
    hook = path/"guides.tcl"
    hook.write_text(hook.read_text().replace("-B ripup.py ", "-B ripup_batch.py "))
    return script


def run(path, verify_only=False):
    revised,info = solve(path)
    files = ("ripup_batch.py","ripup.py","ripup_fit.json","guides.tcl","guides.py")
    info["sha256"].update({f:digest(path/f) for f in files})
    record,saved = path/"repairs.json", path/"repaired.guide"
    text = grid.serialize(revised)
    encoded = json.dumps(info,indent=2,allow_nan=False)+"\n"
    if not verify_only:
        saved.write_text(text)
        record.write_text(encoded)
        return info
    imported = grid.parse((path/"imported.guide").read_text())
    if (saved.read_text() != text or record.read_text() != encoded
            or imported.keys() != revised.keys()
            or any(Counter(imported[n]) != Counter(revised[n]) for n in revised)):
        raise ValueError("rip-up, import or inputs changed")
    for name in ("repaired.guide","repairs.json","imported.guide"):
        info["sha256"][name] = digest(path/name)
    return info


def verify(path):
    return run(path,True)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("path",type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--verify",action="store_true")
    mode.add_argument("--forecast",action="store_true")
    args = parser.parse_args()
    if args.forecast:
        print(json.dumps(solve(args.path)[1],indent=2,allow_nan=False))
    else:
        info = run(args.path,args.verify)
        print("Verified" if args.verify else "Changed",len(info["changed"]),"of",info["nets"])
