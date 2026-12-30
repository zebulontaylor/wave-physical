"""Fan out a shaped pulse from one backbone tap to a bank of dual-rail gates."""

import math

# Resistance in ohms/um, capacitance in fF/um from sky130hd.rc.
MET2 = (0.8929, 0.136233)
MET4 = (0.1567, 0.148128)
BRANCH_WN, LEAF_WN = 2.3, 2.4
PAD_FF = 3.0
# Input load proxies for branch and leaf inverters, excluding wire.
BRANCH_FF, LEAF_FF = 8.5, 9.0


def distribute(root, prefix, outputs, capacity=64, *, tx=False, length=1.0,
               pad_ff=PAD_FF, prune=False):
    """Return a SPICE fragment and counts for one tap.

    Include and.spice for inv. Each output names one dual gate's fast pin,
    or one surf_tx launch pin for tx=True. Use a distinct prefix per tree.
    Capacity is in dual gates, including two slots per transmitter. Length
    scales branch and pin wires together. Supply a tuple to vary each
    group of 32 slots independently. With prune=True a capacitor on the
    parent replaces each subtree with no receivers.
    """
    slots = 2 if tx else 1
    if not isinstance(capacity, int) or not 0 < slots*len(outputs) <= capacity <= 64:
        raise ValueError("tree needs 1–64 occupied or padded dual-gate slots")
    if not prefix or len({x.lower() for x in [root, *outputs]}) != len(outputs)+1:
        raise ValueError("tree needs a prefix and unique root and output nodes")
    branches = math.ceil(capacity/32)
    lengths = length if isinstance(length, tuple) else (length,)*branches
    if len(lengths) != branches:
        raise ValueError("need a length multiplier per branch")
    if any(not math.isfinite(x) or x <= 0 for x in (*lengths, pad_ff)):
        raise ValueError("length and padding must be positive and finite")
    lines = []
    wire_ff = 0.0
    padding = 0.0

    def wire(src, dst, label, um, metal):
        nonlocal wire_ff
        r, c = [v*um for v in metal]
        wire_ff += c
        lines.extend([f"Cwire{label}a {src} 0 {c/2:.9g}f",
                      f"R{label} {src} {dst} {r:.9g}",
                      f"Cwire{label}b {dst} 0 {c/2:.9g}f"])

    active = slots*len(outputs)
    leaves = branches*4
    for b, scale in enumerate(lengths):
        branch = f"{prefix}b{b}"
        if prune and active <= b*32:
            lines.append(f"Cpad{branch} {root} 0 {BRANCH_FF}f")
            padding += BRANCH_FF
            branches -= 1
            leaves -= 4
            continue
        lines.append(f"X{branch} {root} {branch} vdd inv wn={BRANCH_WN}")
        for j in range(4*b, 4*b+4):
            leaf = f"{prefix}l{j}"
            if prune and active <= j*8:
                # All remaining leaves of this branch are empty.
                missing = 4*b+4-j
                cap = missing*(LEAF_FF+25*scale*MET4[1])
                lines.append(f"Cpad{leaf} {branch} 0 {cap:.9g}f")
                padding += cap
                leaves -= missing
                break
            wire(branch, leaf+"i", leaf, 25*scale, MET4)
            lines.append(f"X{leaf} {leaf}i {leaf} vdd inv wn={LEAF_WN}")
            begin = j*8//slots
            pins = outputs[begin:begin+8//slots]
            for k, pin in enumerate(pins):
                wire(leaf, pin, f"{leaf}p{k}", 10*scale, MET2)
            unused = 8 - slots*len(pins)
            if unused:
                cap = unused*(pad_ff + scale*10*MET2[1])
                padding += cap
                lines.append(f"Cpad{leaf} {leaf} 0 {cap:.9g}f")

    return "\n".join(lines)+"\n", {
        "branches": branches, "leaves": leaves, "outputs": len(outputs),
        "inverters": branches+leaves, "wire_ff": round(wire_ff, 6),
        "padding_ff": round(padding, 6),
        "n_width_um": round(branches*BRANCH_WN+leaves*LEAF_WN, 6)
    }
