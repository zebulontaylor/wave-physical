"""Three-cycle receiver and drain for the compact tile."""


def replace_one(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f"unexpected closed-loop template near {old}")
    return source.replace(old, new)


def extend(source, table, controller):
    if (table["capture_cycles"] != 3 or table.get("launch_aware") is not True
            or "tiledcompact_wave dut " not in source):
        raise ValueError("expected three-cycle launch-aware compact tile")
    # Keep the run synchronizer at two stages. Track one more pending word
    # so the last capture on n+3 is readable before drain on n+4.
    bridge = controller[controller.index("module wave_clock_bridge ("):]
    bridge = replace_one(bridge, "module wave_clock_bridge (", "module wave_clock_bridge_three (")
    bridge = replace_one(bridge, "logic [1:0] pending;", "logic [2:0] pending;")
    bridge = replace_one(bridge, "{pending[0], launch_enable}", "{pending[1:0], launch_enable}")
    for old, new in (
        ("wave_clock_bridge bridge (", "wave_clock_bridge_three bridge ("),
        ("latency = 2;", "latency = 3;"),
        ("repeat (2) @(posedge capture_clk[b]);", "repeat (3) @(posedge capture_clk[b]);"),
        ("if (i >= 2 && i < Words)", "if (i - latency + 1 < Words)"),
        ("wrong_index[j][i] = result[j] !== answers[i-(3-latency)][j];",
         "wrong_index[j][i-latency] = result[j] !== answers[i-latency+1][j];"),
        ("if (capture_d[b] !== answers[i][b])",
         '$fdisplay(cal_log, "RESUME %0d %0d %0d %b", now_fs(), b, i, capture_d[b]);\n'
         '                if (capture_d[b] !== answers[i][b])'),
    ):
        source = replace_one(source, old, new)
    return source + "\n" + bridge


def check_restart(events, cal, manifest, clocks, answers):
    """Require all four restarted words on local capture clocks at n+3."""
    observed = sorted((time, int(bit), int(i), int(level)) for time, bit, i, level in events)
    expected = sorted((cal["restart_fs"] + (3 + i) * cal["period_ps"] * 1000 + clocks[pin],
                       bit, i, (answers[i] >> bit) & 1)
                      for bit, pin in enumerate(manifest["captures"]) for i in range(4))
    if observed != expected:
        raise ValueError("wrong restart word, bit or capture time")
    return len(observed)
