"""Select one capture edge and period from training transients, then freeze before holdout."""

from bisect import bisect_left, bisect_right
from contextlib import nullcontext
from hashlib import sha256
import json
from math import ceil, floor
from pathlib import Path

from surfing.compile import emit
from surfing.readout import replay
from surfing.registered_pvt import limits
from surfing.sync.check import slews, transitions
from surfing.tile import trace
from surfing.tile.measure import span

from . import bench, check


def samples(d, time, volts):
    """Return transition bounds relative to launch, including startup from receiver clear."""
    rd = check.receiver(d)
    roots = replay.roots(d)
    vdd = d["supply_v"]
    starts, ends = [], []
    data_slew, clock_slew = [], []
    for i, (pin, clock) in enumerate(zip(rd["pins"]["q"], d["capture_clocks"], strict=True)):
        edges = trace.edges(time, volts[clock], vdd / 2)["rise_ps"]
        delays = [t - r for t, r in zip(edges, roots, strict=True)]
        data_slew.extend(slews(time, volts[pin], vdd))
        clock_slew.extend(slews(time, volts[clock], vdd))
        want = [0] + [word >> i & 1 for word in d["expected"]]
        steps = [(j, b) for j, (a, b) in enumerate(zip(want, want[1:])) if a != b]
        low, high = (transitions(trace.edges(time, volts[pin], x * vdd)) for x in (0.1, 0.9))
        for (j, value), (a, old), (b, new) in zip(steps, low, high, strict=True):
            if old != value or new != value:
                raise ValueError(f"wrong data transition at {pin}")
            before = bisect_left(time, min(a, b)) - 1
            after = bisect_right(time, max(a, b))
            if not 0 <= before < after < len(time):
                raise ValueError(f"truncated edge on {pin}")
            starts.append((time[before] - roots[j] - max(delays), i, j))
            ends.append((time[after] - roots[j] - min(delays), i, j))
    if not starts:
        raise ValueError("no output transition to estimate setup or hold")
    return dict(start=min(starts), end=max(ends), data_slew=span(data_slew), clock_slew=span(clock_slew))


def windows(d, measured):
    """Bound period using every candidate latency that fits the clocked drain.

    For a transition made by word j, the previous value must survive edge
    j+k-1 and the new value must settle by j+k. The measured transition
    delays can change with period, so replay every choice in ngspice.
    """
    period = d["source"]["period_ps"]
    result = []
    for k in range(1, len(d["source"]["words"]) - d["useful"] + 1):
        req = limits.capture(d["corner"], measured["data_slew"], measured["clock_slew"], period, k)
        lower = (measured["end"][0] + req["setup"]) / k
        last = measured["start"][0] - req["hold"]
        upper = last / (k - 1) if k > 1 else None
        if k == 1 and last < 0:
            upper = -1
        result.append(
            dict(cycles=k, min_ps=ceil(lower), max_ps=floor(upper) if upper is not None else None)
        )
    return result


def setting(period, cycles, delay=None, *, phase_ps=None):
    result = dict(
        period_ps=period, cycles=cycles, read_delay_ps=period + period // 4 if delay is None else delay
    )
    if phase_ps is not None:
        result["phase_ps"] = phase_ps
    return result


def launch_slack(report, target):
    """Project latch and transmitter slack at the current data phase.

    Only credit the unused part of a longer period after its extra high time.
    For a shorter period, charge the entire reduction to transmitter trail.
    """
    if "launch" not in report:
        raise ValueError("no measured input margins to balance")
    margin = report["launch"]["slack_ps"]
    period = report["source"]["period_ps"]
    delta = target - period
    growth = max(0, target // 2 - period // 2)
    return min(margin["ext_pre"], margin["tx_pre"]), min(
        margin["ext_post"] + delta, margin["tx_post"] + delta - growth
    )


def shared_phase(report, target):
    """Maximize the smaller projected margin on a 5 ps grid within the low half-cycle."""
    pre, post = launch_slack(report, target)
    original = report["data_offset_ps"]
    # An 80 ps linear data ramp must fit between adjacent root crossings.
    first = 5 * ceil((target // 2 - target + 40) / 5)
    center = max(first, min(-40, original + (pre - post) / 2))
    grid = {5 * floor(center / 5), 5 * ceil(center / 5)}

    def score(phase):
        shift = phase - original
        return min(pre - shift, post + shift), -abs(shift), -phase

    phase = max(grid, key=score)
    return phase, round(score(phase)[0], 3)


def proposals(d, report, ranges, *, balance=False):
    """Prefer an unchanged period, then the nearest feasible 5 ps grid point."""
    period = d["source"]["period_ps"]
    minimum = 240
    margins = report.get("launch", {}).get("slack_ps", {})
    extra = 2 * d["step_ps"]
    if balance:
        # Moving the data phase redistributes this sum between lead and trail.
        room = sum(launch_slack(report, period)) - 2 * extra
        minimum = max(minimum, period - (room if room >= 0 else 2 * room))
    # With the default data phase, a longer period moves the next input
    # earlier by this fraction. The pulse high time grows by half the change.
    lead = 1 / 3 if d.get("corner") == "ss" else 0.2
    for name, gain in (
        ("tx_pre", lead),
        ("tx_post", 0.5 - lead),
        ("ext_pre", lead),
        ("ext_post", 1 - lead),
        ("low", 0.5),
    ):
        if (not balance or name == "low") and margins.get(name, 0) < 0:
            minimum = max(minimum, period + (5 - margins[name]) / gain)
    for name in ("high", "low"):
        slack = report.get("output", {}).get("margin_ps", {}).get(name, 0)
        if slack < 0:
            minimum = max(minimum, period + 2 * (5 - slack))
    if any(k not in {"capture", "input", "read"} for k in report["errors"]):
        minimum = max(minimum, period * 1.05)
    options = []
    for band in ranges:
        k = band["cycles"]
        # Keep two sampling steps of extra slack when the predicted interval permits it.
        lower = max(minimum, band["min_ps"] + extra / k)
        upper = band["max_ps"]
        if upper is not None:
            upper -= extra / max(1, k - 1)
        if upper is not None and lower > upper:
            lower = max(minimum, band["min_ps"])
            upper = band["max_ps"]
        lo = 5 * ceil(lower / 5)
        hi = 5 * floor(upper / 5) if upper is not None else max(period, lo)
        if hi < lo:
            continue
        candidate = max(lo, min(hi, period))
        phase = None
        if balance:
            phase, reserve = shared_phase(report, candidate)
            if reserve < extra:
                continue
        if candidate == period:
            for stamp in report["read_candidates_ps"]:
                delay = stamp - k * period
                if 20 < delay < 2 * period:
                    options.append(setting(period, k, delay, phase_ps=phase))
        options.append(setting(candidate, k, phase_ps=phase))
    return sorted(
        options, key=lambda item: (abs(item["period_ps"] - period), abs(item["cycles"] - d["cycles"]))
    )


def encode(value):
    return (json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()


def save(path, value):
    body = encode(value)
    path.write_bytes(body)
    return sha256(body).hexdigest()


def trial(d, work, lock):
    bench.stage(d, work)
    with lock():
        bench.run.simulate(work)
    report = check.measure(d, work)
    save(work / "results.json", report)
    return report


def brief(d, work, report):
    return dict(
        path=work.name,
        period_ps=d["source"]["period_ps"],
        cycles=d["cycles"],
        read_delay_ps=d["read_delay_ps"],
        read_ps=report["read_ps"],
        passed=report["passed"],
        errors=report["errors"],
        samples_sha256=report["samples_sha256"],
        deck_sha256=report["deck_sha256"],
        graph_sha256=report["graph_sha256"],
        results_sha256=sha256((work / "results.json").read_bytes()).hexdigest(),
    )


def qualify(record, report, balance):
    """Keep the electrical verdict separate from the optional two-step launch reserve."""
    if not balance:
        return record["passed"]
    record["phase_ps"] = report["data_offset_ps"]
    record["reserve_ps"] = 2 * report["step_ps"]
    record["launch_slack_ps"] = None
    if "launch" in report:
        record["launch_slack_ps"] = min(launch_slack(report, record["period_ps"]))
    record["qualified"] = (
        record["passed"]
        and record["launch_slack_ps"] is not None
        and record["launch_slack_ps"] >= record["reserve_ps"]
    )
    return record["qualified"]


def select(
    g,
    rows,
    work,
    *,
    corner="tt",
    route=None,
    max_trials=3,
    holdout=None,
    folded=True,
    weak=False,
    lock=nullcontext,
    period=None,
    require_disjoint=False,
    balance=False,
    _replay=None,
):
    """Run a bounded search. Invoke holdout() only after writing a passing frozen.json."""
    if type(max_trials) is not int or max_trials < 1:
        raise ValueError("need at least one training trial")
    if holdout is not None and not callable(holdout):
        raise ValueError("pass a function that loads holdout rows after the freeze")
    if period is not None and (type(period) is not int or period < 240):
        raise ValueError("invalid initial period")
    work = Path(work)
    work.mkdir(parents=True)
    rows = list(rows)
    attempts = []
    plan = dict(corner=corner, trials=attempts, selected=None, holdout=None, errors={})
    now = setting(period if period is not None else emit.PERIOD_PS[corner], 2)
    if balance:
        plan["balance"] = True
        now["phase_ps"] = bench.default_phase(corner, now["period_ps"])
    tried = []

    def build(vectors, schedule):
        return bench.design(
            g,
            vectors,
            corner,
            period=schedule["period_ps"],
            capture=schedule["cycles"],
            read_ps=schedule["read_delay_ps"],
            phase_ps=schedule.get("phase_ps"),
            route=route,
            folded=folded,
            weak=weak,
        )

    for index in range(max_trials):
        dest = work / f"trial-{index}"
        d = build(rows, now)
        # Replay replaces training measurements only. The proposal policy
        # and the one frozen holdout trial are shared with a fresh run.
        report = trial(d, dest, lock) if _replay is None else _replay.measure(d, dest)
        record = brief(d, dest, report)
        attempts.append(record)
        tried.append(now)
        if qualify(record, report, balance):
            plan["selected"] = now
            frozen = dict(schedule=now, corner=corner, training=record, annotation=d["annotation"])
            plan["frozen_sha256"] = save(work / "frozen.json", frozen)
            break
        if index + 1 >= max_trials:
            plan["errors"]["training"] = "trial limit"
            break
        try:
            time, volts = trace.read_raw(dest / "trace.raw", d["source"]["stop_ps"])
            bounds = record["transition_bounds"] = samples(d, time, volts)
            ranges = record["period_ranges"] = windows(d, bounds)
            candidates = proposals(d, report, ranges, balance=balance)
        except ValueError as exc:
            plan["errors"]["training"] = str(exc)
            break
        next_choice = next((x for x in candidates if x not in tried), None)
        if not next_choice:
            plan["errors"]["training"] = "no untried common setting inside the measured timing bounds"
            break
        now = next_choice

    if _replay is not None:
        _replay.verify(plan)
    if plan["selected"] and holdout is not None:
        other = list(holdout())
        if other == rows:
            raise ValueError("holdout repeats the training burst")
        if require_disjoint and {w for w, _ in other} & {w for w, _ in rows}:
            raise ValueError("holdout repeats an input word from training")
        if sha256((work / "frozen.json").read_bytes()).hexdigest() != plan["frozen_sha256"]:
            raise ValueError("frozen schedule changed before holdout")
        check_design = build(other, plan["selected"])
        if (
            check_design["annotation"] != d["annotation"]
            or check_design["physical_kinds"] != d["physical_kinds"]
        ):
            raise ValueError("hardware changed for holdout")
        check_dir = work / "holdout"
        report = trial(check_design, check_dir, lock)
        plan["holdout"] = brief(check_design, check_dir, report)
        if not qualify(plan["holdout"], report, balance):
            plan["errors"]["holdout"] = report["errors"] or {"balance": "insufficient launch reserve"}
    plan["passed"] = not plan["errors"]
    plan["verdict"] = "pass" if plan["passed"] else "fail"
    save(work / "schedule.json", plan)
    return plan
