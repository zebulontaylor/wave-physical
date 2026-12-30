"""Bind compile_io's measured latch and flop timing to a frozen registered experiment."""

from hashlib import sha256
import re

from surfing.compact import launch
from surfing.compile.check import GUARD_PS
from surfing.compile_io import bench, check, schedule
from surfing.reference import hd


def validate(row):
    """Require the original capture latency and guarded port reads including drain metadata."""
    src = row["source"]
    n, k, delay = row["useful"], row["cycles"], row["read_delay_ps"]
    if (row["annotation"]["mode"] != "extracted" or not row["annotation"]["coupled"]
            or row["high_ps"] != src["high_ps"] or n < 2 or k < 1 or n+k > len(src["words"])
            or len(row["expected"]) != len(src["words"])
            or row["read_ps"] != k*src["period_ps"]+delay):
        raise ValueError("expected a fixed registered latency on a coupled route")
    for shift, samples in zip((-GUARD_PS, 0, GUARD_PS), row["port_samples"], strict=True):
        if len(samples) != n:
            raise ValueError("incomplete registered burst")
        for i, sample in enumerate(samples):
            root = src["rise_ps"] + i*src["period_ps"]
            if (sample["time_ps"] != root + row["read_ps"] + shift or
                    int(sample["expected"], 16) != row["expected"][i]):
                raise ValueError("wrong registered read time or expected output")


def design(graph, words, route, row, probe_dir):
    """Rebuild the nominal interface, including the original drain and HD devices."""
    src = row["source"]
    count = len(src["words"]) - row["useful"]
    if len(words) != row["useful"]:
        raise ValueError("registered vectors must exclude the repeated drain clocks")
    default = max(row["cycles"], 3, (graph["depth"]+3)//4)
    # An explicit drain also selects the short quiet tail in compile_io.
    default_tail = max(5*src["period_ps"],
                       (10+2*graph["depth"])*bench.emit.PERIOD_PS[row["corner"]]//6)
    tail = src["stop_ps"] - src["rise_ps"] - (len(src["words"])-1)*src["period_ps"]
    drain = None if count == default and tail == default_tail else count
    d = bench.design(graph, words, row["corner"], period=src["period_ps"],
                     capture=row["cycles"], read_ps=row["read_delay_ps"],
                     phase_ps=row["data_offset_ps"], high_ps=src["high_ps"],
                     drain=drain, route=route, folded=row["profile"] != "tight",
                     weak=row["profile"] == "weak")
    hd.stage(probe_dir, row["corner"])
    d["cell_files"].update({"hd.spice":(probe_dir/"hd.spice").read_text(),
                            "latch.spice":launch.latch()})
    return d


def metadata(d):
    return dict(cycles=d["cycles"], read_delay_ps=d["read_delay_ps"], useful=d["useful"],
                port_bits=d["useful"]*len(d["capture_q"]),
                hd_pins_sha256=sha256((hd.HERE/"models.sha256").read_bytes()).hexdigest(),
                hd_cells=d["annotation"]["hd_cells"])


def reserve(row):
    """Apply compile_io's two-step launch reserve at the frozen period."""
    if "launch" not in row:
        return False
    return min(schedule.launch_slack(row, row["source"]["period_ps"])) >= 2*row["step_ps"]


def measure(d, dest):
    result = check.measure(d, dest)
    validate(result)
    log = (dest/"run.log").read_text().lower()
    rows = re.findall(r"no\. of data rows\s*:\s*(\d+)", log)
    if rows != [str(result["samples"])] or "abort" in log:
        raise ValueError(f"incomplete simulation at {dest}")
    return result


def margins(r):
    """Use the registered output interval at the requested read, never the SR diagnostic."""
    read = r["read_ps"]
    bands = [[round(read-a, 3), round(b-read, 3)] for a, b in r["common_ps"] if a <= read <= b]
    drivers = r["drivers"]
    output = r.get("output", {})
    bad = [sum(word["bad_bits"] for word in group) for group in r["port_samples"]]
    return dict(q_bad_bits=bad[1], q_guard_bad_bits=bad, q_failure=r["errors"].get("read"),
                q_margin_ps=bands[0] if bands else None,
                events_sha256=r.get("events_sha256"), drivers_passed=drivers["passed"],
                input=r.get("input"),
                tx_witness={k: v[0] for k, v in r.get("input_witness", {}).items()
                            if k in ("tx_pre", "tx_post")},
                launch_slack_ps=r.get("launch", {}).get("slack_ps"),
                capture_budget_ps=output.get("budget_ps"),
                capture_margin_ps=output.get("margin_ps"), quiet_ps=r["tail"]["quiet_ps"],
                max_skew_ps={k: v["sinks"]["skew_ps"][-1] for k, v in drivers["groups"].items()
                             if v.get("sinks", {}).get("skew_ps")})
