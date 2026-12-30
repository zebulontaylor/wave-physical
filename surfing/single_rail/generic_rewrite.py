"""Generate equivalent compressor networks before choosing relay boundaries."""

from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass

import networkx as nx

from . import sizes


PARITY = {"xor2_1": "xnor2_1", "xnor2_1": "xor2_1"}
SHARED = {"a22oi_1": "xor2_1", "o22ai_1": "xnor2_1"}


def _kind(gates, net):
    kind = gates[net][0]
    return sizes.BASE.get(kind, kind)


@dataclass(frozen=True)
class Compressor:
    pair: int | str
    total: int | str
    carry: int | str
    operands: tuple[int | str, int | str, int | str]


def compressors(graph, gates, outputs):
    """Match a private parity pair and a majority on the same three operands.

    In a shared carry, either stack can take the pair and third operand.
    The other stack must take the original inputs to the parity gate.
    """
    outputs = set(outputs)
    for pair in gates:
        if pair in outputs or _kind(gates, pair) not in PARITY:
            continue
        a, b = gates[pair][1].values()
        users = set(graph.successors(pair))
        for total in graph.successors(pair):
            if _kind(gates, total) not in PARITY:
                continue
            other = set(gates[total][1].values()) - {pair}
            if len(other) != 1:
                continue
            c, = other
            if len({a, b, c}) != 3:
                continue
            for carry in graph.successors(c):
                kind = _kind(gates, carry)
                pins = gates[carry][1]
                if kind == "maj3_1" and users == {total} and set(pins.values()) == {a, b, c}:
                    yield Compressor(pair, total, carry, (a, b, c))
                if kind not in SHARED or users != {total, carry} or _kind(gates, pair) != SHARED[kind]:
                    continue
                stacks = [{pins[p + "1"], pins[p + "2"]} for p in "AB"]
                if {a, b} in stacks and {pair, c} in stacks:
                    yield Compressor(pair, total, carry, (a, b, c))


def _flip(gates, net):
    gates[net] = PARITY[_kind(gates, net)], gates[net][1]


def _majority(graph, gates, outputs, match):
    """Complement private products to implement the inverted majority directly."""
    pair, total, carry = match.pair, match.total, match.carry
    a, b, c = match.operands
    if _kind(gates, carry) == "maj3_1":
        return
    uses = ((a, pair), (b, pair), (c, total))
    # Only replace ANDs. NANDs already have the shorter product path.
    if any(net in outputs or net not in gates or _kind(gates, net) != "and2_1"
           or set(graph.successors(net)) != {user, carry} for net, user in uses):
        return
    for net in match.operands:
        gates[net] = "nand2_1", gates[net][1]
    # Two inversions cancel at the first XOR. The third reverses the sum.
    _flip(gates, total)
    gates[carry] = "maj3_1", dict(A=a, B=b, C=c)


def _share(graph, gates, outputs, match):
    """Absorb a carry inversion into parity consumers when all accept it."""
    pair, carry = match.pair, match.carry
    if _kind(gates, carry) != "maj3_1" or carry in outputs:
        return
    consumers = list(graph.successors(carry))
    if not consumers or any(_kind(gates, net) not in PARITY for net in consumers):
        return
    if any(list(gates[net][1].values()).count(carry) != 1 for net in consumers):
        return
    for net in consumers:
        _flip(gates, net)
    a, b, c = match.operands
    kind = "a22oi_1" if _kind(gates, pair) == "xor2_1" else "o22ai_1"
    gates[carry] = kind, dict(A1=a, A2=b, B1=pair, B2=c)


def _reassociate(gates, match, arrival):
    """Put the latest operand on the last parity gate and the direct carry pin."""
    pair, total, carry = match.pair, match.total, match.carry
    a, b, c = sorted(match.operands, key=arrival.get)
    if arrival[c] <= arrival[match.operands[2]]:
        return
    gates[pair] = gates[pair][0], dict(A=a, B=b)
    gates[total] = gates[total][0], dict(A=pair, B=c)
    if _kind(gates, carry) in SHARED:
        gates[carry] = gates[carry][0], dict(A1=a, A2=b, B1=pair, B2=c)


def _split(gates, match, fresh):
    """Give the carry its own propagate term and remove the shared XOR load."""
    a, b, c = match.operands
    kind = _kind(gates, match.carry)
    if kind not in SHARED:
        return
    # A22OI ignores propagate when both operands are high. O22AI ignores
    # it when both are low. OR and AND agree with parity on the other rows.
    if kind == "o22ai_1":
        prop = fresh("and2_1", A=a, B=b)
    else:
        prop = fresh("inv_1", A=fresh("nor2_1", A=a, B=b))
    gates[match.carry] = kind, dict(A1=a, A2=b, B1=prop, B2=c)


def _generate(gates, match, fresh):
    """Expose the generate and propagate terms as separate cut candidates."""
    a, b, c = match.operands
    pair, total, carry = match.pair, match.total, match.carry
    if _kind(gates, carry) not in SHARED:
        return
    if _kind(gates, pair) == "xnor2_1":
        _flip(gates, pair)
        _flip(gates, total)
    generate = fresh("and2_1", A=a, B=b)
    gates[carry] = "a22oi_1", dict(A1=generate, A2=generate, B1=pair, B2=c)


def _graph(gates, inputs):
    graph = nx.DiGraph()
    graph.add_nodes_from(inputs)
    for net, (_, pins) in gates.items():
        graph.add_edges_from((src, net) for src in pins.values())
    return graph


def variants(graph, gates, inputs, outputs, *, limit=4):
    """Yield distinct, uncut mappings with the original input and result nets."""
    if type(limit) is not int or limit < 0:
        raise ValueError("expected a nonnegative variant limit")
    if not limit:
        return
    arrival = {}
    order = list(nx.topological_sort(graph))
    for net in order:
        arrival[net] = max((arrival[src] + 1 for src in graph.predecessors(net)), default=0)
    # A split buys a separate carry path at the cost of extra logic. Start
    # with carries on the longest paths and leave short cones shared.
    remaining = {}
    for net in reversed(order):
        remaining[net] = max((remaining[dst] + 1 for dst in graph.successors(net)), default=0)
    depth = max(arrival.values(), default=0)
    matches = list(compressors(graph, gates, outputs))
    users = defaultdict(list)
    for match in matches:
        users[match.pair].append(match)
    # A parity node may feed multiple equivalent majorities. Leave an
    # ambiguous match alone so a later edit cannot invalidate the first.
    matches = [match for match in matches if len(users[match.pair]) == 1]
    outputs = set(outputs)
    seen = [gates]
    for label in ("majority", "shared", "split", "generate", "carry"):
        child = deepcopy(gates)
        next_net = max(graph, default=0)

        def fresh(kind, **pins):
            nonlocal next_net
            next_net += 1
            child[next_net] = kind, pins
            return next_net

        for match in matches:
            if label == "majority":
                _majority(graph, child, outputs, match)
            elif label == "shared":
                _share(graph, child, outputs, match)
            elif label == "split" and arrival[match.carry] + remaining[match.carry] == depth:
                _split(child, match, fresh)
            elif label == "generate" and arrival[match.operands[2]] >= arrival[match.pair]:
                _generate(child, match, fresh)
            elif label == "carry":
                _reassociate(child, match, arrival)
        if child in seen:
            continue
        seen.append(child)
        yield label, _graph(child, inputs), child
        if len(seen) > limit:
            break
