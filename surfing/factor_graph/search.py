"""Minimize alignment relays over tap assignments and greedy compressor schedules."""

from dataclasses import replace
from itertools import combinations
import json

from surfing.factor_graph.plan import VARIANTS, certify, schedule


HEIGHTS = (4, 8, 12, 16, 12, 8, 4, 0, 0, 0)


def compress(plan, arrivals, half, weight):
    """Reduce one weight and return its relay cost and outgoing carry levels."""
    taps = plan.taps
    count = 0
    carries = []
    bits = list(arrivals)
    while len(bits) > 1:
        bits.sort()
        arity = 2 if len(carries) == half else 3
        level = bits[arity-1]+1
        if level >= len(taps):
            return None
        for x in bits[:arity]:
            gap = taps[level]-taps[x]
            stride = 1 if plan.keep_long is not None and gap >= plan.keep_long else plan.stride
            count += max(0, (gap-1)//stride)
        carries.append(level)
        bits[:arity] = [level]
    extra = plan.extend[weight] if weight < len(plan.extend) else 0
    count += max(0, taps[-1]-plan.lead+extra-taps[bits[0]])
    return count, tuple(carries)


def fewest(plan):
    """Keep the least expensive prefix per distinct multiset of incoming carry times."""
    if plan.relays:
        raise ValueError("apply wire-specific relays after scheduling")
    states = {(): (0, ())}
    for weight, height in enumerate(HEIGHTS):
        frontier = {}
        for incoming, (prior, halves) in states.items():
            arrivals = (0,)*height + incoming
            # Exactly one half adder for an even column and none for an odd one.
            options = (-1,) if len(arrivals) % 2 else range(len(arrivals)//2)
            for h in options:
                result = compress(plan, arrivals, h, weight)
                if result is None:
                    continue
                relays, timing = result
                cost = prior+relays, (*halves, max(h, 0))
                if timing not in frontier or cost < frontier[timing]:
                    frontier[timing] = cost
        states = frontier
    return states[()]


def explore(base):
    """Restrict each assist to two consecutive depths. Charge the full TX bank separately."""
    options = []
    # The first tap is full. Sharing steps 2 and 3 exceeds the 64-gate limit.
    for merged in combinations(range(4, 12), 11-base.taps[-1]):
        if any(y-x == 1 for x, y in zip(merged, merged[1:])):
            continue
        taps = tuple(i-sum(k <= i for k in merged) for i in range(1, 12))
        plan = replace(base, taps=taps)
        count, halves = fewest(plan)
        g = schedule(replace(plan, halves=halves))
        stat = certify(g)
        if count != sum(n["op"] == "sbuf" for n in g["nodes"]):
            raise ValueError("relay cost disagrees with emitted graph")
        options.append(dict(relays=count, taps=taps, halves=halves, loads=stat["tap_loads"]))
    return sorted(options, key=lambda row: row["relays"])


if __name__ == "__main__":
    for name in ("cut2", "tail", "balanced"):
        plans = explore(VARIANTS[name])
        print(name, len(plans), json.dumps(plans[:3]))
