"""Remeasure a registered training search and test one frozen setting on new words."""

import json
from contextlib import nullcontext
from hashlib import sha256
from pathlib import Path
from shutil import copyfile

from . import bench, check, schedule


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


class _Training:
    def __init__(self, source, work, max_trials):
        self.source = Path(source).resolve()
        self.work = Path(work)
        if self.work.resolve().is_relative_to(self.source):
            raise ValueError("use a fresh output outside the registered training directory")
        self.saved = (self.source / "schedule.json").read_bytes()
        plan = json.loads(self.saved)
        self.records = plan["trials"]
        if (
            plan["passed"] is not True
            or plan["verdict"] != "pass"
            or not plan["selected"]
            or plan["errors"]
            or plan["holdout"] is not None
            or (self.source / "holdout").exists()
            or not 1 <= len(self.records) <= max_trials
        ):
            raise ValueError("expected a passing registered training run without a holdout")
        paths = [f"trial-{i}" for i in range(len(self.records))]
        if [t["path"] for t in self.records] != paths or {
            p.name for p in self.source.glob("trial-*")
        } != set(paths):
            raise ValueError("registered trial directories differ from the training history")
        self.frozen = plan["frozen_sha256"]
        if digest(self.source / "frozen.json") != self.frozen:
            raise ValueError("changed frozen training setting")

    def measure(self, d, dest):
        """Rebuild every model locally. Only the original raw samples are linked."""
        old = self.source / dest.name
        if not old.is_dir():
            raise ValueError(f"training replay requires an unsaved trial {dest.name}")
        bench.stage(d, dest)
        if {f.name for f in old.glob("*.spice")} != {f.name for f in dest.glob("*.spice")}:
            raise ValueError(f"different training model list in {dest.name}")
        for f in [dest / "run.sp", *dest.glob("*.spice")]:
            if f.read_bytes() != (old / f.name).read_bytes():
                raise ValueError(f"different generated training input {dest.name}/{f.name}")
        copyfile(old / "run.log", dest / "run.log")
        (dest / "trace.raw").symlink_to(old / "trace.raw")
        report = check.measure(d, dest)
        schedule.save(dest / "results.json", report)
        if (old / "results.json").read_bytes() != (dest / "results.json").read_bytes():
            raise ValueError(f"different training measurement in {dest.name}")
        for folder in (old, dest):
            events = folder / "pins.json"
            if report.get("events_sha256") != (digest(events) if events.exists() else None):
                raise ValueError(f"changed capture events in {dest.name}")
        return report

    def intact(self):
        if (self.source / "schedule.json").read_bytes() != self.saved:
            raise ValueError("training history changed during replay")
        for folder in (self.source, self.work):
            if digest(folder / "frozen.json") != self.frozen:
                raise ValueError("frozen setting changed during replay")
            for record in self.records:
                if digest(folder / record["path"] / "results.json") != record["results_sha256"]:
                    raise ValueError("training report changed during replay")

    def verify(self, plan):
        # Compare rejected proposals and measured limits as well as the winner.
        # The scheduler calls this before the first read of any holdout words.
        if not plan["selected"] or schedule.encode(dict(plan, passed=True, verdict="pass")) != self.saved:
            raise ValueError("registered search differs from the saved training history")
        self.intact()


def resume(
    g,
    rows,
    work,
    source,
    *,
    holdout,
    corner="tt",
    route=None,
    period=None,
    folded=True,
    weak=False,
    max_trials=3,
    balance=False,
    require_disjoint=True,
    lock=nullcontext,
):
    """Remeasure a registered search in a new directory using the original training options.

    Pass the registered subdirectory itself as source. The caller checks the
    enclosing run's policy, layout and schedule digests before invoking resume.
    The holdout loader runs once, only after the full training replay agrees.
    """
    if not callable(holdout):
        raise TypeError("registered continuation needs a deferred holdout loader")
    replay = _Training(source, work, max_trials)

    def load():
        values = list(holdout())
        replay.intact()
        return values

    plan = schedule.select(
        g,
        rows,
        work,
        corner=corner,
        route=route,
        max_trials=max_trials,
        period=period,
        folded=folded,
        weak=weak,
        balance=balance,
        require_disjoint=require_disjoint,
        lock=lock,
        holdout=load,
        _replay=replay,
    )
    replay.intact()
    return plan
