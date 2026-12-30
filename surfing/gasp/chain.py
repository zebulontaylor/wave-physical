"""Build a terminated backwards GasP chain for a SPICE deck."""



def chain(depth, loads=None, root="clk", prefix="f", reset="rst"):
    """Emit a chain with one tap per stage, starting at prefix0.

    Include and.spice and gasp.spice first. Drive reset high at startup.
    Each tap gets 1 fF of wire load plus 5 fF per absent dual-rail gate,
    up to four gates. With loads omitted, supply the gate loads externally.
    """
    counts = [4] * depth if loads is None else list(loads)
    if depth < 1 or len(counts) != depth or any(c < 0 for c in counts):
        raise ValueError("need a nonnegative gate count for each tap")
    lines = [f"X{prefix}inject {root} {prefix}p0 {reset} vdd inject"]
    for j, count in enumerate(counts):
        name = f"{prefix}{j}"
        lines += [f"X{name} {prefix}p{j} {prefix}p{j+1} {name} {reset} vdd gasp",
                  f"C{name} {name} 0 {1 + 5*max(4-count, 0)}f"]
    lines.append(f"X{prefix}drain {prefix}p{depth} vdd drain")
    return "\n".join(lines) + "\n"
