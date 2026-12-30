"""Select FAST connections for a leveled dual-rail graph before simulation."""

from collections import Counter
from math import isfinite

from surfing.boost_power.loads import LIMIT_FF
from .emit import levels


PROFILES = ("weak", "mixed", "static", "products", "off")


def _choice(node, profile, fanout, receivers, protected, choices):
    i, op = node["id"], node["op"]
    # The Weak library already omits output bias on ANDs and relays.
    if op not in ("sand", "sbuf"):
        return "weak", "keep output bias on majority and parity gates"
    if i in protected:
        return "recharge", "in the fan-in of a protected gate, including the gate itself"
    if i in receivers:
        return "recharge", "drives a receiver directly"
    if op == "sand":
        if profile in ("products", "off") and node["level"] == 1:
            return "off", "both operands come directly from transmitters"
        return "recharge", "retain timed precharge on AND gates in this profile or level"
    if profile in ("static", "off"):
        return "off", "internal relay, including shared loads and consecutive relays"
    if profile != "mixed":
        return "recharge", "retain timed precharge on relays in this profile"
    if fanout[i] > 1:
        return "recharge", "drives two loads"
    parent = choices.get(node["args"][0])
    if parent and parent["assist"] == "off":
        return "recharge", "restore timed precharge after a static relay"
    return "off", "single internal load with a timed predecessor"


def explain(g, profile="mixed", *, protect=(), restore=(), wire_ff=None):
    """Return a decision and its reason for every gate, keyed by physical pair ID.

    Weak uses the existing library. Mixed replaces isolated single-load relays.
    Static replaces all internal relays. Products replaces only first-level
    ANDs. Off combines Static and Products. Keep direct receiver drivers timed.

    Protect restores Weak masters for a failing gate and its entire fan-in.
    Restore changes just the named gates to timed recharge.
    Optional wire_ff gives the larger of the two incident wire capacitances
    in fF per gate. A loaded XOR3 needs a separate drive check. Selection
    alone cannot establish pulse overlap, reset or correct receiver capture.
    """
    levels(g)
    if profile not in PROFILES:
        raise ValueError(f"unknown FAST profile {profile!r}")
    ids = {node["id"] for node in g["nodes"]}
    loads = {} if wire_ff is None else wire_ff
    marked = tuple(protect)
    restored = set(restore)
    for i in (*marked, *restored, *loads):
        if type(i) is not int or i not in ids:
            raise ValueError(f"unknown gate ID {i!r}")
    if any(type(c) not in (int, float) or not isfinite(c) or c < 0 for c in loads.values()):
        raise ValueError("expected finite nonnegative wire capacitance in fF")

    # One reverse pass covers shared cones without revisiting reconvergent paths.
    protected = set(marked)
    fanout = Counter(g["outputs"])
    for node in reversed(g["nodes"]):
        fanout.update(node["args"])
        if node["id"] in protected:
            protected.update(node["args"])

    receivers = set(g["outputs"])
    choices = {}
    for node in g["nodes"]:
        i, op = node["id"], node["op"]
        assist, reason = _choice(node, profile, fanout, receivers, protected, choices)
        if i in restored:
            if assist == "weak":
                raise ValueError(f"gate {i} has no recharge-only implementation")
            assist, reason = "recharge", "restore timed recharge near a short training pulse"
        row = dict(op=op, level=node["level"], fanout=fanout[i], assist=assist, reason=reason)
        if i in loads:
            row["wire_ff"] = loads[i]
            row["needs_drive_review"] = op == "sxor3" and loads[i] > LIMIT_FF
        choices[i] = row
    return choices


def select(g, profile="mixed", *, protect=(), restore=(), wire_ff=None):
    """Map each gate to weak bias, timed recharge alone, or a static cell (off)."""
    choices = explain(g, profile, protect=protect, restore=restore, wire_ff=wire_ff)
    return {i: row["assist"] for i, row in choices.items()}
