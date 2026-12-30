"""Check routed clock and data connectivity and the retained carry-save branches."""
from route import BASE, PREFIX, plan_file, read, run
from equiv.check import graph, compare, remove_cts
from trial import apply_edits, digest


def clock_names(sources):
    # remove_cts traces /CLK pins. Keep the original cell types for comparison.
    return {pin.replace("/CLK_N", "/CLK").replace("/GATE", "/CLK"): net
            for pin, net in sources.items()}


def verify(build, top, mode, lib):
    folder = build / top
    route = build / "route" / top
    if digest(folder / "mapped.v") != (route / "mapped.sha256").read_text().split()[0]:
        raise ValueError("mapped netlist differs from route input")
    (route / "read.ys").write_text(f"""read_liberty -lib -ignore_miss_func "{lib}"
read_verilog -noautowire routed.v
hierarchy -check -top {top}
check -assert
write_json routed.json
""")
    run(["yosys", "read.ys"], route, "read.log")
    routed = read(route / "routed.json")["modules"][top]
    mapped = read(folder / "mapped.json")["modules"][top]
    types, paths = graph(routed)
    expected, pins = graph(mapped)
    paths = clock_names(paths)
    remove_cts(routed, expected, clock_names(pins), types, paths, None)
    compare("routed cell", expected, types)
    compare("routed connection", clock_names(pins), paths)

    # Rebuild the original graph, including every internal padding stage.
    base = read(folder / "base.json")
    plan = read(plan_file(mode))
    apply_edits(base, plan, BASE, digest(folder / "base.v"))
    kinds, wires = graph(base["modules"][BASE])
    if mode.startswith("fall"):
        kinds["tie_reset"] = PREFIX + "conb_1"
    for bit in range({"low3": 3, "low": 4}.get(mode, 10)):
        name, sink = f"store_{bit}", f"_{502+bit}_/D"
        if bit < 4:
            kind, clock = "dfxtp_1", "CLK"
        elif mode.startswith("fall"):
            kind, clock = "dfrtn_1", "CLK_N"
            wires[name + "/RESET_B"] = "tie_reset/HI"
        else:
            kind, clock = "dlxtp_1", "GATE"
        stages = int(bit == 4) + int(mode.endswith("pad") and bit in (4, 5, 6))
        if "lean" in mode:
            stages = int(bit >= 4)
        if mode in ("latchleanpad", "latchleanfix") and bit in (4, 5, 6):
            stages += 1
        count = sum(edit["count"] for edit in plan["edits"] if edit["sink"] == sink)
        for _ in range(count - stages):
            inst = wires[sink].split("/")[0]
            if not inst.startswith("wp_delay_"):
                raise ValueError(f"missing carry-save stage at {sink}")
            kinds.pop(inst)
            wires[sink] = wires.pop(inst + "/A")
        if (mode == "latchleanpad" and stages == 2) or (mode == "latchleanfix" and bit in (5, 6)):
            kinds[wires[sink].split("/")[0]] = PREFIX + "clkdlybuf4s25_1"
        kinds[name] = PREFIX + kind
        wires[name + "/" + clock] = "@clk[0]"
        wires[name + "/D"], wires[sink] = wires[sink], name + "/Q"
    compare("storage cell", kinds, expected)
    compare("storage connection", wires, pins)
    return mapped
