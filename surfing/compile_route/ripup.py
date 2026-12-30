"""Exchange occupied guide tracks to shorten long detours before detailed routing."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from dataclasses import dataclass
import heapq
import json
from math import fsum
from pathlib import Path
import re
import shutil

from surfing.compile_route import guides
from surfing.compile_route.guides import grid
from surfing.pre_rc.guide import RAW
from surfing.wires.report import digest, group, resistance


@dataclass(frozen=True)
class PathTree:
    nodes: frozenset
    edges: frozenset
    cap_ff: float
    via_count: int

    @classmethod
    def make(cls, nodes, edges, pitch):
        vias = sum((x,y,z+1) in nodes for x,y,z in nodes)
        cap = fsum(RAW["cap_ff"][max(z, 2)-2] for _,_,z in edges)*pitch/1000
        return cls(frozenset(nodes), frozenset(edges), round(cap,6), vias)

    def boxes(self, pitch, die):
        boxes = grid.strips(self.nodes, self.edges, pitch)
        return [(x,y,die[0] if a == die[0]//pitch*pitch else a,
                 die[1] if b == die[1]//pitch*pitch else b,z) for x,y,a,b,z in boxes]


def access(layout, row, tree, pitch, macros):
    """Project met1 landings onto the met2 pin only where their grid cells coincide."""
    points = {(x,y,2) for x,y,z in tree.nodes if z in (1,2)}
    cells = set()
    for key in [row["driver"], *row["sinks"]]:
        if ":" not in key or layout.kind(key.split(":")[0]) not in layout.lef:
            return None
        actual = grid.access_cells(layout, key, tree.nodes, pitch, macros)
        if not actual:
            actual = grid.access_cells(layout, key, points, pitch, macros)
        if not actual:
            return None
        if not cells:
            root = min(actual)
        cells.update(actual)
    if not 1 < len(cells) <= guides.PIN_CELLS:
        return None
    return root, frozenset(cells)


def span(pins):
    xs, ys, _ = zip(*pins)
    return max(xs)-min(xs)+max(ys)-min(ys)


class Solver:
    def __init__(self, layout, routes, pitch, free, die, macros):
        rows, self.peers = guides.classes(layout.graph)
        self.rows = rows
        self.family = {}
        self.weights = json.loads(Path(__file__).with_name("ripup_fit.json").read_text())["weights"]
        if rows.keys() != routes.keys():
            raise ValueError("guide inventory differs")
        if tuple(max(p[i] for p in free)+1 for i in (0,1)) != tuple(w//pitch for w in die):
            raise ValueError("die and capacity grid differ")
        if min(free.values()) < 0:
            raise ValueError("overflow in input guide grid")
        self.pitch, self.die, self.free = pitch, die, free.copy()
        self.trees, self.terminals, self.holders = {}, {}, defaultdict(set)
        for name, boxes in routes.items():
            tree = self.trees[name] = PathTree.make(*grid.expand(boxes, pitch, die), pitch)
            try:
                self.family[name] = group(name)
            except ValueError:
                self.family[name] = rows[name]["class"]
            if rows[name]["class"] == "port":
                continue
            ends = access(layout, rows[name], tree, pitch, macros)
            if ends:
                self.terminals[name] = ends
                for edge in tree.edges:
                    if edge[2] == 1:
                        # Only tracks in use by a movable core signal can be
                        # exchanged below met2. No fresh track is assumed.
                        self.free[edge] = 0
                        self.free[edge[0]+1,edge[1],1] = 0
                    if edge in self.free:
                        self.holders[edge].add(name)
        free = self.free
        self.original = self.trees.copy()
        self.initial = free.copy()
        self.ceilings = self.distribution(self.original)
        self.max_imbalance = max((abs(self.trees[n].cap_ff-self.trees[p].cap_ff)
                                  for n,p in self.peers.items()
                                  if n in routes and p in routes),default=0.)
        self.adj = {}
        for p in sorted(free):
            x,y,z = p
            adj = []
            for sign in (-1,1):
                via = x,y,z+sign
                if via in free:
                    adj.append((via,None,5))
                q = x+sign*(z%2),y+sign*(1-z%2),z
                if q in free:
                    edge = min(p,q)
                    if free[edge] > 0 or self.holders[edge]:
                        adj.append((q,edge,(17,11,14,10,10)[z-1]))
            self.adj[p] = adj

    def release(self, name, tree, charge):
        for e in tree.edges:
            if e in self.free:
                self.free[e] += charge
                if charge > 0:
                    self.holders[e].remove(name)
                else:
                    self.holders[e].add(name)

    def set_tree(self, name, tree):
        self.release(name, self.trees[name], +1)
        self.release(name, tree, -1)
        self.trees[name] = tree

    def tree(self, name, avoid, locked, penalty=0, padding=7):
        """Grow shortest paths from the current tree to the nearest uncovered pin."""
        root, pins = self.terminals[name]
        xs,ys,_ = zip(*pins)
        x0, x1 = min(xs)-padding,max(xs)+padding
        y0, y1 = min(ys)-padding,max(ys)+padding
        if (x1-x0+1)*(y1-y0+1) > 5000:
            return None
        old = self.trees[name].edges
        points, edges = {root}, set()
        while pins-points:
            queue = [(0,p) for p in sorted(points)]
            parents = {}
            cost = dict.fromkeys(points,0)
            while queue:
                c,p = heapq.heappop(queue)
                if c != cost[p]:
                    continue
                if p in pins and p not in points:
                    break
                for q,e,w in self.adj[p]:
                    if q in points or not (x0<=q[0]<=x1 and y0<=q[1]<=y1):
                        continue
                    if e:
                        if e in avoid:
                            continue
                        supply = self.free[e]+int(e in old)
                        if supply < 1:
                            if not penalty or supply < 0 or not self.holders[e]-locked:
                                continue
                            w += penalty
                        elif e not in old:
                            w += 5//supply
                    alt = c+w
                    if alt < cost.get(q,10**8):
                        parents[q], cost[q] = (p,e), alt
                        heapq.heappush(queue,(alt,q))
            else:
                return None
            while p not in points:
                points.add(p)
                p,e = parents[p]
                if e:
                    edges.add(e)
        return PathTree.make(points, edges, self.pitch)

    def resolve(self, target, peak):
        owners = {}
        while True:
            blocked = [e for e in self.trees[target].edges if self.free[e] < 0]
            if not blocked:
                return owners,None
            locked = {target, *owners.keys()}
            edge = min(blocked,key=lambda e:(len(self.holders[e]-locked),e))
            choices = []
            for n in sorted(self.holders[edge]-locked):
                old = self.trees[n]
                candidate = self.tree(n,set(blocked),locked,padding=7)
                if not candidate:
                    continue
                delta = candidate.cap_ff-old.cap_ff
                if candidate.cap_ff > max(old.cap_ff,min(peak-1,42)) or delta > 12:
                    continue
                vias = candidate.via_count-old.via_count
                if vias > 8:
                    continue
                benefit = sum(e in old.edges for e in blocked)
                choices.append(((delta+0.3*vias-3*benefit,n), n, candidate))
            if not choices or len(owners) >= 8:
                for n,tree in owners.items():
                    self.set_tree(n,tree)
                return {},edge
            _,n,candidate = min(choices)
            owners[n] = self.trees[n]
            self.set_tree(n,candidate)

    def optimize(self, name):
        old = self.trees[name]
        best = None
        failed = set()
        for penalty in (0, 12, 25, 38, 9, 52, 27, 65, 12, 75, 18, 15, 10, 8):
            trial = self.tree(name,failed,{name},penalty)
            if not trial or trial.cap_ff > old.cap_ff-2:
                continue
            self.set_tree(name,trial)
            originals, miss = self.resolve(name,old.cap_ff)
            if miss:
                failed.add(miss)
            else:
                edits = {n:self.trees[n] for n in [name,*originals]}
                gain = old.cap_ff-trial.cap_ff+sum(o.cap_ff-edits[n].cap_ff for n,o in originals.items())
                score = (round(gain-.5*len(originals),6), -trial.cap_ff, -trial.via_count)
                prior = dict(originals)
                prior[name] = old
                if gain>=2 and self.safe(prior) and (best is None or best[0]<score):
                    best = score,edits
                for n,t in originals.items():
                    self.set_tree(n,t)
            self.set_tree(name,old)
            if not miss and penalty:
                break
        if best:
            for n,t in best[1].items():
                self.set_tree(n,t)
            return list(best[1])
        return []

    def safe(self, prior):
        """A displaced neighbor must not inherit a new peak or a long-route flag."""
        savings = 0.
        for n,old in prior.items():
            tree = self.trees[n]
            cap = self.forecast(n,tree)
            limit = self.ceilings[self.family[n]]
            if (tree.cap_ff > limit["peak_ff"] or cap > limit["fitted_peak_ff"]
                    or tree.cap_ff > max(50.,old.cap_ff)
                    or cap > max(50.,self.forecast(n,old))):
                return False
            peer = self.peers.get(n)
            if peer in self.trees and abs(tree.cap_ff-self.trees[peer].cap_ff)>self.max_imbalance:
                return False
            savings += self.forecast(n,old)-cap
        return savings > 0.


    def forecast(self, n, tree):
        base,slope,via,sinks = self.weights
        return round(base+slope*tree.cap_ff+via*tree.via_count+
                     sinks*(len(self.rows[n]["sinks"])-1),6)

    def distribution(self, trees):
        values = {}
        for n,t in trees.items():
            key = self.family[n]
            values.setdefault(key, []).append((t.cap_ff, self.forecast(n,t), n))
        report = {}
        for k,items in sorted(values.items()):
            raw,_,name = max(items)
            report[k] = dict(nets=len(items), peak=name, peak_ff=raw, fitted_peak_ff=max(x[1] for x in items),
                             over_50_ff=sum(x[0]>50 for x in items), total_ff=round(fsum(x[0] for x in items),6))
        return report

    def solve(self):
        order = sorted(self.terminals,key=lambda n:(-max(self.trees[n].cap_ff,
                       self.forecast(n,self.trees[n])),n))
        changes, self.examined = {}, []
        for n in order[:20]:
            if self.trees[n].cap_ff < 25:
                continue
            if len(self.trees[n].edges)-span(self.terminals[n][1]) < 5:
                continue
            self.examined.append(n)
            result = self.optimize(n)
            if result:
                changes[n] = result
        return changes

    def check(self):
        """Recompute track budgets from complete final trees, independently of the search."""
        available = self.initial.copy()
        edited = {}
        for n,tree in self.trees.items():
            old = self.original[n]
            if old == tree:
                continue
            root, pins = self.terminals[n]
            if not pins <= tree.nodes:
                raise ValueError("lost terminal access")
            for e in old.edges - tree.edges:
                if e in available:
                    available[e] += 1
            for e in tree.edges - old.edges:
                available[e] -= 1
            if grid.expand(tree.boxes(self.pitch,self.die),self.pitch,self.die) != (tree.nodes,tree.edges):
                raise ValueError("guide serialization changed the tree")
            # A zero-cost reachability traversal also catches isolated via islands.
            graph = [((x,y,z),(x+z%2,y+1-z%2,z),0) for x,y,z in tree.edges]
            graph.extend(((x,y,z),(x,y,z+1),0) for x,y,z in tree.nodes if (x,y,z+1) in tree.nodes)
            resistance(graph, root, tree.nodes)
            def metrics(t):
                return dict(steps=len(t.edges), vias=t.via_count, cap_ff=t.cap_ff,
                            fitted_ff=self.forecast(n,t))
            edited[n] = dict(family=self.family[n], partner=self.peers.get(n),
                             before=metrics(old), after=metrics(tree))
        if available != self.free or min(available.values()) < 0:
            raise ValueError("capacity mismatch")
        return edited


def install(path, script):
    script = guides.install(path, script)
    for name in ("ripup.py","ripup_fit.json"):
        shutil.copyfile(Path(__file__).with_name(name), path/name)
    hook = path/"guides.tcl"
    hook.write_text(hook.read_text().replace("-B guides.py ", "-B ripup.py "))
    return script


def solve(path):
    raw = (path/"route.guide").read_text()
    routes = grid.parse(raw)
    if grid.serialize(routes) != raw:
        raise ValueError("guide parse did not round trip")
    graph = json.loads((path/"graph.json").read_text())
    if graph.get("topology") == "compiled_registered":
        layout = grid.CorePins(path,graph)
    else:
        layout = grid.placement(path)
    macros = dict(re.findall(r"^MACRO (\w+)\s+(.*?)^END \1$", (path/"cells.lef").read_text(),
                             re.S | re.M))
    pitch,free = grid.capacity((path/"capacity.tsv").read_text())
    die = grid.die_size(path)
    engine = Solver(layout,routes,pitch,free,die,macros)
    transactions = engine.solve()
    commits = engine.check()
    revised = routes.copy()
    for n in commits:
        revised[n] = engine.trees[n].boxes(pitch,die)
    record = dict(nets=len(routes), eligible=len(engine.terminals), examined=engine.examined,
                  groups=len(transactions), transactions=transactions, changed=commits,
                  prior=engine.distribution(engine.original), final=engine.distribution(engine.trees),
                  pitch_nm=pitch, sha256={f:digest(path/f) for f in guides.FILES})
    return revised,record


def run(path, verify_only=False):
    revised,info = solve(path)
    files = ("ripup.py","ripup_fit.json","guides.tcl","guides.py")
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
