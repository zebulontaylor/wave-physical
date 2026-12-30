"""Recheck the registered partials, pulse accounting and margins without ngspice."""

import sys
from argparse import ArgumentParser
from bisect import bisect_right
from hashlib import sha256
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.dot8 import bench, measure, trim, waveform
from surfing.dot8.bench import FIRST, HERE, PERIOD, reg
from surfing.tile.measure import span


def require(condition, issue):
    if not condition:
        raise ValueError(issue)


def check_results(row, gated=False):
    """Check a full five-clock burst with either five or two arithmetic fronts."""
    slots = row["slots"]
    active = [i for i, pair in enumerate(slots) if pair is not None]
    fronts = 2 if gated else 5
    words = []
    for i in active:
        lo, hi = bench.halves(slots[i])
        words.extend([lo] + [hi] * (fronts - 1))
    roots = [FIRST + j * PERIOD for j in range(len(slots) + 1)]
    require(row["source"] == dict(stop_ps=roots[-1] + 780, words=words), "unexpected source")
    require(
        (row["corner"], row["supply_v"], row["temperature_c"], row["step_ps"]) == ("tt", 1.8, 25, 5),
        "unexpected operating point",
    )
    require(
        row["includes_sha256"] == reg.read(HERE.parent / "registered_pvt/models.json")["tt"],
        "model mismatch",
    )
    require(row["hardware"] == bench.hardware(), "unexpected original cells")
    route = reg.read(HERE.parent / "registered_route/dot4_reg.json")["route"]
    ann = row["annotation"]
    require(
        ann["route"] == "dot4_reg"
        and ann["coupled"]
        and ann["connected_pins"] == 2576
        and ann["spef_sha256"] == route["sha256"]["routed.spef"]
        and ann["graph_sha256"] == route["sha256"]["graph.json"],
        "wrong route",
    )

    clocks = row["bursts"]
    require(
        clocks["cpu"]["rise_ps"] == roots
        and clocks["cpu"]["fall_ps"] == [t + 380 for t in roots]
        and clocks["cpu"]["high_ps"] == [380, 380],
        "wrong CPU edges",
    )
    for name, count in (("source", 5 * len(active)), ("port", 5 * len(active)), ("select", len(active))):
        events = clocks[name]
        rises, falls = events["rise_ps"], events["fall_ps"]
        require(
            len(rises) == len(falls) == count and all(a < b for a, b in zip(rises, falls)), "clock count"
        )
        require(events["high_ps"] == span([f - r for r, f in zip(rises, falls)]), "clock width")
        if count > 1:
            lows = span([r - f for f, r in zip(falls, rises[1:])])
            require(events["low_ps"] == lows and lows[0] > 0, "clock low time")
    require(len(clocks["bursts"]) == len(active), "wrong burst count")
    for j, i in enumerate(active):
        times = clocks["source"]["rise_ps"][j * 5 : j * 5 + 5]
        select = [clocks["select"][k][j] for k in ("rise_ps", "fall_ps")]
        for k in range(5 * j, 5 * (j + 1)):
            end = times[k % 5 + 1] if k % 5 < 4 else roots[i + 1]
            require(
                clocks["source"]["rise_ps"][k]
                < clocks["port"]["rise_ps"][k]
                < clocks["port"]["fall_ps"][k]
                < end,
                "wrong driven port pulse",
            )
        require(
            roots[i] < times[0] < select[0] < times[1] < times[4] < select[1] < roots[i + 1],
            "misplaced select",
        )
        require(
            clocks["bursts"][j]
            == dict(
                slot=i,
                rise_ps=[round(t - roots[i], 3) for t in times],
                intervals_ps=span([b - a for a, b in zip(times, times[1:])]),
                select_ps=span([t - roots[i] for t in select]),
            ),
            "clock timing",
        )
    require([r["slot"] for r in row["pins"]] == active, "wrong sampled slots")
    banks = row["banks"]
    require(
        set(banks) == {"input", "request", "latch", "capture", "shadow", "cpu"}, "incomplete bank checks"
    )
    for name, bank in banks.items():
        require(measure.margins(bank["measured_ps"], name) == bank, "stale guard for " + name)
    for j, pins in enumerate(row["pins"]):
        i = pins["slot"]
        require(pins["words"] == bench.halves(slots[i]), "wrong lane order")
        for index, bit in enumerate(pins["bits"]):
            # The fourth macro clock stores the low partial. At clock five the
            # shadow flops copy it while the macro flops capture the high one.
            for clock, bank, pulse in (
                (bit[0], "capture", 3),
                (bit[1], "shadow", 4),
                (bit[2], "capture", 4),
            ):
                a, b = banks[bank]["measured_ps"][f"delay_{int(index >= 7)}"]
                delay = round(clock - clocks["source"]["rise_ps"][5 * j + pulse], 3)
                require(a <= delay <= b, "wrong local capture edge")
            require(
                bit[4] < bit[1] < bit[5]
                and bit[7] < roots[i + 1] < bit[8]
                and bit[10] < roots[i + 1] < bit[11],
                "sample outside Q interval",
            )
    require(row["reads"] == measure.summarize(row["pins"]), "different partial readout")
    require([x["slot"] for x in row["return_levels"]] == active, "missing output rail checks")
    for levels, reply in zip(row["return_levels"], row["reads"], strict=True):
        low, high = levels["low_max_mv"], levels["high_min_mv"]
        require(
            low is not None
            and low <= 180
            and ((high is None and reply["expected_sum"] == 0) or (high is not None and high >= 1620)),
            "output outside 10/90%",
        )
    idle = row["idle_excursions"]
    held_high = sum((p["words"][0] & p["words"][1]).bit_count() for p in row["pins"])
    require(
        held_high == idle["held_high"]
        and (not held_high or idle["min_d_v"] > 0.9 and idle["min_tx_v"] >= 1.62)
        and (
            idle["count"] == 0
            and idle["worst"] is None
            or idle["count"] > 0
            and 0.18 < idle["worst"][0] < 0.9
        ),
        "idle select change",
    )
    setup = banks["cpu"]["measured_ps"]["setup"][0]
    hold = banks["cpu"]["measured_ps"]["hold"][0]
    require(
        min(r["valid_before_ps"] for r in row["reads"]) == setup
        and min(r["valid_after_ps"] for r in row["reads"]) == hold,
        "CPU interval mismatch",
    )
    for tag, key in (("tx_lead", "tx_pre"), ("tx_trail", "tx_post")):
        amount, bit, index, x, y = row[tag]
        slack = x - y if key == "tx_pre" else y - x
        require(
            0 <= bit < 32
            and 0 <= index < len(words)
            and round(slack, 3) == amount == banks["latch"]["measured_ps"][key][0],
            "TX witness",
        )
    a = row["arithmetic"]
    for key, n in (("drivers", 306), ("sinks", 534), ("receivers", 10), ("timing", 274)):
        require(a["counts"][key]["pins" if key == "timing" else "pairs"] == n, "pulse coverage")
    require(a["ordered_driver_pulses"] == 306 * len(words), "driver count")
    require(len(a["useful_handoffs"]) == len(active), "handoff count")
    for j, pair in enumerate(a["useful_handoffs"]):
        witness = pair["live"]["witness"]
        start, end = pair["tx"]["rise_ps"]
        require(
            pair["new_launch"] == pair["live"]["new_launch"] == fronts * j + 1
            and pair["live"]["old_arithmetic_high"] > 0
            and pair["live"]["input_span_ps"] == [start, end]
            and witness["rise_ps"] < start <= end < witness["fall_ps"],
            "no useful overlap",
        )
        for bank in ("tx", "products"):
            item = pair[bank]
            lead = round(pair["old_rx_ps"][0] - item["rise_ps"][1], 3)
            require(
                lead == item["lead_rx_ps"] and lead > 0 and item["before_first_rx"] == item["pairs"] == 64,
                "missing second wave",
            )
    good = not any(x["failures"] for x in a["counts"].values()) and not a["timing_failures"]
    for family, groups in (
        ("taps", 12),
        ("timing", 274),
        ("transmitters", 64),
        ("gates", 242),
        ("logic_inputs", 534),
        ("receiver_inputs", 10),
    ):
        q = a["quality"][family]
        require(q["groups"] == groups and q["expected_rises"] == groups * len(words), "pulse population")
        good &= (
            not q["incomplete_groups"]
            and q["observed_rises"] == q["expected_rises"]
            and q["min_peak"]["volts"] >= 1.62
            and q["max_reset"]["volts"] < 0.18
        )
    require(bool(good) == a["passed"], "pulse verdict")
    e = row["energy"]
    require(
        len(e["root_intervals_pj"]) == len(roots)
        and abs(e["before_first_edge_pj"] + sum(e["root_intervals_pj"]) - e["supply_energy_pj"]) < 0.00001
        and abs(1.8 * e["supply_charge_pc"] - e["supply_energy_pj"]) < 0.00001,
        "energy accounting",
    )
    passed = (
        good
        and not row["errors"]
        and row["tail"]["quiet_ps"] > 0
        and all(b["passed"] for b in banks.values())
        and all(not x["errors"] for x in row["reads"])
    )
    require(row["passed"] == passed, "wrong result")
    return passed


def check_probe(p, load, spef):
    require(
        p["select_ff"] == load
        and p["spef_sha256"] == spef
        and p["solver"] == "SPARSE"
        and p["selected_cells"] == 158
        and p["channels"] == 32
        and p["stop_ps"] == 3450
        and p["step_ps"] == 5,
        "wrong launch fixture",
    )
    a, b, c = p["rises_ps"]
    require(FIRST < a < a + p["select_after_clk_ps"] < b < c < p["stop_ps"], "probe select")
    for name in ("tx_lead_slack_ps_bit", "tx_trail_slack_ps_bit"):
        value, bit = p[name]
        require(value > 0 and 0 <= bit < 32, "probe margin")
    require(p["passed"], "failed launch probe")


def check_plot(row):
    data = reg.read(HERE / "waveform.json")
    require(
        data["samples_sha256"] == row["samples_sha256"]
        and data["issue_ps"] == FIRST
        and data["markers"] == waveform.markers(row, data["overlap"])
        and set(data["signals"]) == {pin for _, pin, _ in waveform.PINS}
        and data["time_unit"] == "ps"
        and data["voltage_unit"] == "mV"
        and data["max_linear_error_mv"] == 5,
        "waveform source",
    )
    for points in data["signals"].values():
        require(all(x[0] < y[0] for x, y in zip(points, points[1:])), "sample order")
    joint = data["overlap"]
    sample = joint["sample_ps"]
    require(FIRST + 2950 - row["step_ps"] <= sample <= FIRST + 2950, "joint sample time")
    for pin in ("n67", "t247"):
        trace = data["signals"][pin]
        i = bisect_right([p[0] for p in trace], sample)
        (a, x), (b, y) = trace[i - 1 : i + 1]
        estimated = x + (y - x) * (sample - a) / (b - a)
        mv = joint["pins"][pin[1:]][int(pin[0] == "n")]
        require(abs(estimated - mv) <= 5.01, "chart differs from simultaneous rail sample")
    require((HERE / "waveform.svg").read_text() == waveform.render(data), "stale waveform plot")


def verify(route=False):
    probes = reg.read(HERE / "trim.json")
    for load, name, probe in zip((14.41, 9.41), ("cpu", "cpu_trim"), probes, strict=True):
        row = reg.read(HERE / f"{name}.json")
        require(
            row["slots"] == [list(x) for x in bench.PATTERNS["cpu"]] and row["select_ff"] == load,
            "different command or select load",
        )
        require(check_results(row), "failed connected run")
        check_probe(probe, load, row["annotation"]["spef_sha256"])
        if name == "cpu":
            check_plot(row)
        if route:
            d = bench.circuit(bench.PATTERNS["cpu"], trim=bench.Trim(select=load))
            for deck, case in ((d["deck"], row), (trim.circuit(load)["deck"], probe)):
                require(sha256(deck.encode()).hexdigest() == case["deck_sha256"], "changed SPICE network")
        reads = [sample["observed"] for sample in row["reads"]]
        margin = min(v for bank in row["banks"].values() for v in bank["slack_ps"].values())
        print(f"{name} partials {reads}, smallest margin {margin:.3f} ps")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument(
        "--route", action="store_true", help="rebuild and check the decks from the local route"
    )
    verify(parser.parse_args().route)
