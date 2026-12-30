"""Replay frozen coupled surfing designs with per-MOS mismatch or opposing Vth0 shifts."""

from hashlib import sha256
import math
import re

from surfing.compile import check, emit
from surfing.power_opt.clock import choose
from surfing.reference.hd import PREFIX


def split(kinds, data_mv):
    """Shift transmitter, arithmetic and receiver thresholds together against the timing cells."""
    shifts = {}
    for inst, kind in kinds.items():
        if kind in emit.ARITY or kind in ("surf_tx", "surf_tx2", "surf_rx"):
            shifts[inst] = data_mv
        elif re.fullmatch(r"(inv|surf_tap)_\d+", kind):
            shifts[inst] = -data_mv
        elif kind.startswith(PREFIX):
            master = kind.removeprefix(PREFIX)
            # clkinv_4 serves both external data pins and clock distribution.
            if master in ("dfxtp_1", "dlxtn_1", "bufinv_16") or (
                    master == "clkinv_4" and re.fullmatch(r"xinv\d+", inst)):
                shifts[inst] = data_mv
            elif master in ("clkbuf_4", "clkinv_2", "clkinv_4") and inst.startswith(
                    ("xcap", "xlc", "xsp")):
                shifts[inst] = -data_mv
            else:
                raise ValueError(f"unclassified boundary cell {inst}: {kind}")
        else:
            raise ValueError(f"unclassified master {inst}: {kind}")
    if set(shifts.values()) != {data_mv, -data_mv} or not data_mv:
        raise ValueError("need data and timing cells and nonzero differential stress")
    return shifts


def stresses(seeds, mv):
    if len(set(seeds)) != len(seeds) or any(s < 0 for s in seeds) or mv < 0:
        raise ValueError("need unique nonnegative seeds and nonnegative split")
    for seed in seeds:
        yield f"mm{seed}", seed, 0
    if mv:
        yield f"d{mv}", 0, mv
        yield f"t{mv}", 0, -mv


def settings(frozen):
    """Use a coupled holdout report or the training winner and default from power_opt."""
    if "cycles" in frozen:
        from .registered import validate
        validate(frozen)
        return {frozen["high_ps"]: frozen}
    if "holdout" not in frozen:
        q = frozen["q"]
        if not (frozen["annotation"].get("coupled") and q["fixed"] and
                q["read_ps"] == frozen["read_ps"] and q["guard_ps"] == check.GUARD_PS):
            raise ValueError("expected a fixed guarded read on a coupled route")
        src = frozen["source"]
        width = src.get("high_ps", src["period_ps"]/2)
        return {int(width) if int(width) == width else width: frozen}
    train, held = frozen["train"], frozen["holdout"]
    base = frozen["baseline_ps"]
    selected = int(choose(train))
    if (not frozen.get("route") or frozen["selected_ps"] != selected or
            set(held) != {str(base), str(selected)} or train[str(base)]["verdict"] != "pass"):
        raise ValueError("expected routed default and training winner")
    ref = held[str(base)]
    if ref["source"]["period_ps"] != 2*base:
        raise ValueError("default pulse must have 50% duty")
    for h, row in [*train.items(), *held.items()]:
        if row["source"].get("high_ps", row["source"]["period_ps"]/2) != int(h):
            raise ValueError("pulse does not match archive label")
    for row in [*train.values(), *held.values()]:
        if any(row[k] != ref[k] for k in ("graph_sha256", "spef_sha256", "read_ps", "step_ps",
                                          "corner", "data_offset_ps", "includes_sha256")):
            raise ValueError("expected identical timing, graph and route across trials")
        if row["source"]["period_ps"] != ref["source"]["period_ps"]:
            raise ValueError("period differs across trials")
    for row in train.values():
        if row["source"]["words"] != train[str(base)]["source"]["words"]:
            raise ValueError("training words differ across trials")
        if set(row["source"]["words"]) & set(ref["source"]["words"]):
            raise ValueError("training and holdout must be disjoint")
    if any(row["source"]["words"] != ref["source"]["words"] for row in held.values()):
        raise ValueError("holdout words differ across trials")
    return {h: held[str(h)] for h in (base, selected)}


def design(graph, words, route, profile, row, probe_dir=None):
    """Match the exact nominal deck before replacing any devices."""
    if (profile not in ("folded", "tight", "weak") or not math.isfinite(row["read_ps"])
            or row["read_ps"] <= check.GUARD_PS):
        raise ValueError("expected generated Folded, Weak or Tight cells and a fixed read")
    src = row["source"]
    if "cycles" in row:
        from .registered import design as registered
        d = registered(graph, words, route, row, probe_dir)
    else:
        last = src["rise_ps"] + (len(words)-1)*src["period_ps"]
        tail = (src["stop_ps"]-last)//src["period_ps"]
        d = emit.layout(emit.design(graph, words, row["corner"], period=src["period_ps"],
                                   high_ps=src.get("high_ps"), step=row["step_ps"],
                                   offset_ps=row["data_offset_ps"], folded=profile != "tight",
                                   weak=profile == "weak", tail_cycles=tail), route)
    meta = emit.metadata(d)
    if (any(meta[k] != row[k] for k in ("graph_sha256", "deck_sha256", "source", "supply_v",
                                        "temperature_c", "step_ps")) or
            ("expected" in row and row["expected"] != meta["expected"]) or
            meta["annotation"]["spef_sha256"] != row.get("annotation", row)["spef_sha256"] or
            any(sha256(body.encode()).hexdigest() != row["includes_sha256"][key]
                for key, body in d["cell_files"].items())):
        raise ValueError("different graph, clock, stimulus, route or cell library")
    return d
