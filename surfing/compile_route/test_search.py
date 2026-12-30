"""Exercise training-only route selection without an OpenROAD or SPICE process."""

import unittest
from argparse import Namespace
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from surfing.compile_route import search
from surfing.compile_route.ranking import measure, physical, read, select
from surfing.compile_route.route import write
from surfing.wires.report import digest


def candidate(period=720, margin=90.0, area=100.0, load=10.0, energy=4.0):
    return {
        "verdict": "pass",
        "errors": {},
        "period_ps": period,
        "time_margin_ps": margin,
        "voltage_margin_v": 0.1,
        "physical": {"area": area, "load": load},
        "pj_per_launch": energy,
        "stop_ps": 8000,
    }


class Selection(unittest.TestCase):
    def test_electrical_gate_then_period_and_time(self):
        rows = {
            "invalid": {"verdict": "fail", "errors": {"q": 1}},
            "baseline": candidate(),
            "slower": candidate(period=800, margin=105, area=1.0),
            "weak": candidate(margin=84.0),
        }
        report = select(rows, 5.0)
        self.assertEqual(report["winner"], "baseline")
        self.assertEqual(set(report["penalties"]), {"baseline"})
        self.assertEqual(
            report["rejected"],
            {
                "invalid": "electrical_failure",
                "slower": "slower_period",
                "weak": "insufficient_relative_margin",
            },
        )
        self.assertIsNone(select({"bad": rows["invalid"]}, 5.0)["winner"])

    def test_minimize_largest_penalty(self):
        rows = {
            "a": candidate(area=110.0, load=10.0),
            "b": candidate(area=100.0, load=14.0),
            "c": candidate(area=102.0, load=10.5, margin=86.0),
        }
        self.assertEqual(select(rows, 5.0)["winner"], "c")
        self.assertEqual(select(dict(reversed(rows.items())), 5.0), select(rows, 5.0))
        rows["c"]["physical"]["area"] = float("nan")
        with self.assertRaisesRegex(ValueError, "invalid"):
            select(rows, 5.0)

    def test_ignore_incomparable_energy_windows(self):
        rows = {"a": candidate(energy=10.0), "b": candidate(energy=1.0, load=11.0)}
        rows["b"]["stop_ps"] = 5000
        self.assertEqual(select(rows, 5.0)["winner"], "a")

    def test_forbid_fixed_read_challenge(self):
        with TemporaryDirectory() as temp:
            path = Path(temp)
            write(path / "audit.json", {})
            write(path / "results.json", {"q": {"fixed": True}})
            with self.assertRaisesRegex(ValueError, "fixed read"):
                measure(None, None, path, path / "results.json")

    def test_join_archived_routes_and_training(self):
        root = Path(__file__).resolve().parent
        records = root / "evidence"
        suffix = {"base": "", "guides": "_guides", "placement": "_place", "both": "_both"}
        for top in ("small_hd_wave", "add8_wave"):
            ledger = read(records / "selection" / f"{top}.json")
            runs = ledger["candidates"]
            self.assertEqual(set(runs), suffix.keys())
            self.assertEqual(select(runs, ledger["shared"]["step_ps"]), ledger["selection"])
            for label, variant in suffix.items():
                audit = records / "routes" / f"{top}{variant}.json"
                train = root.parent / "compile/evidence" / ("routed" + variant) / f"{top}_tt.json"
                self.assertEqual(digest(audit), runs[label]["audit_sha256"])
                self.assertEqual(digest(train), runs[label]["training_sha256"])
                self.assertEqual(physical(read(audit)), runs[label]["physical"])
                self.assertEqual(read(train)["annotation"]["spef_sha256"], runs[label]["spef_sha256"])
                self.assertFalse(read(train)["q"]["fixed"])


class BoundedTrials(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.args = Namespace(
            out=Path(temp.name) / "test",
            rtl=["design.sv"],
            manifest="ports.json",
            corner="tt",
            merge=False,
            tight=False,
            train="train.hex",
            periods=[720],
            duties=None,
            offsets=None,
            stagnation=3,
            timeout=60,
            lock_timeout=10,
            utilization=0.55,
            placement_seed=37,
            routes=4,
            route_seconds=120,
            first_pass=False,
            reuse=None,
        )

    def record(self, path, status="pass", route=None, **data):
        write(path / "policy.json", {"settings": {"timeout": 60}, "versions": {"python": "3"}})
        route = route or path / "layout"
        run = dict(
            status=status,
            policy_sha256=digest(path / "policy.json"),
            stages={"route": {"folder": str(route)}},
            **data,
        )
        write(path / "run.json", run)
        return run

    def test_mismatched_sources_and_schedules(self):
        trial = self.args.out
        trial.mkdir()
        run = self.record(trial)
        ledger = {}
        search.bind_policy(trial, run, ledger, {})
        for settings in ({"placement": "optimized", "guides": True}, {"timeout": 15}):
            write(trial / "policy.json", {"settings": settings, "versions": {"python": "3"}})
            run["policy_sha256"] = digest(trial / "policy.json")
            search.bind_policy(trial, run, ledger, {})
        write(trial / "policy.json", {"settings": {"periods": [720]}})
        with self.assertRaisesRegex(ValueError, "changed after"):
            search.bind_policy(trial, run, ledger, {})
        run["policy_sha256"] = digest(trial / "policy.json")
        with self.assertRaisesRegex(ValueError, "differ across"):
            search.bind_policy(trial, run, ledger, {})
        run["graph_sha256"] = "graph"
        write(trial / "schedule.json", {"graph_sha256": "graph", "periods_ps": [680]})
        write(trial / "selection.json", {"graph_sha256": "graph", "periods_ps": [720]})
        run["stages"]["evaluate"] = {"selection_sha256": digest(trial / "selection.json")}
        with self.assertRaisesRegex(ValueError, "timing grid"):
            search.bind_policy(trial, run, {}, {})

    def test_invalid_cli_inputs_write_rejection(self):
        out = self.args.out.with_suffix(".json")
        argv = [
            "search",
            "rank",
            "graph",
            "vectors",
            "--candidate",
            "a",
            "absent",
            "train",
            "--out",
            str(out),
        ]
        with patch("sys.argv", argv), redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            search.main()
        self.assertEqual(read(out)["status"], "invalid")
        self.assertIsNone(read(out)["selection"]["winner"])

    def test_guide_order(self):
        self.assertEqual(search.next_policy({"base", "placement"}, "placement"), "both")
        self.assertEqual(search.next_policy({"base", "placement"}, "base"), "guides")

    def test_solver_budget(self):
        def trial(cmd, *, check):
            self.assertFalse(check)
            path = Path(cmd[cmd.index("--out") + 1])
            self.assertNotIn("--holdout", cmd)
            self.assertEqual(cmd[cmd.index("--stop-after") + 1], "train")
            (path / "layout").mkdir(parents=True)
            self.record(path)
            write(path / "layout/execution.json", {"openroad_seconds": 60})
            return Namespace(returncode=0)

        with (
            patch.object(search.subprocess, "run", side_effect=trial) as solver,
            patch.object(search, "training", return_value=("g", "r", (1000, 25))),
            patch.object(search, "compare", return_value={"selection": {"winner": "base"}}),
        ):
            winner = search.search(self.args)
        self.assertEqual(solver.call_count, 2)
        self.assertEqual(winner.name, "01_base")
        self.assertEqual(read(self.args.out / "search.json")["status"], "selected")

    def test_replay_existing_route_without_solver(self):
        route = self.args.out.parent / "existing"
        route.mkdir()
        self.args.reuse = [route]
        self.args.routes = None

        def trial(cmd, *, check):
            self.assertFalse(check)
            self.assertNotIn("--routed", cmd)
            self.assertNotIn("--guides", cmd)
            self.assertNotIn("--timeout", cmd)
            self.assertEqual(cmd[cmd.index("--route") + 1], str(route))
            path = Path(cmd[cmd.index("--out") + 1])
            path.mkdir()
            self.record(path, route=route)
            return Namespace(returncode=0)

        with (
            patch.object(search.subprocess, "run", side_effect=trial) as solver,
            patch.object(search, "training", return_value=("g", "r", (1000, 25))),
            patch.object(search, "compare", return_value={"selection": {"winner": "replay1"}}),
        ):
            winner = search.search(self.args)
        self.assertEqual(solver.call_count, 1)
        self.assertEqual(winner.name, "01_replay1")
        self.assertEqual(read(self.args.out / "search.json")["solver_budget_seconds"], 0)

    def test_no_fit_then_complete_rejection(self):
        self.args.routes = 2

        def trial(cmd, *, check):
            self.assertFalse(check)
            path = Path(cmd[cmd.index("--out") + 1])
            (path / "layout").mkdir(parents=True)
            if path.name == "01_base":
                write(path / "layout/placement_failure.json", {"failure": "NoFit", "error": "no interval"})
                self.record(path, status="fail", failed_stage="route")
            else:
                self.assertEqual(path.name, "02_base")
                self.assertLess(float(cmd[cmd.index("--utilization") + 1]), 0.55)
                self.assertEqual(int(cmd[cmd.index("--placement-seed") + 1]), 38)
                write(path / "layout/execution.json", {"openroad_seconds": 5})
                self.record(path, status="fail", failed_stage="evaluate")
                write(path / "selection.json", {"status": "inhibit"})
            return Namespace(returncode=2)

        with (
            patch.object(search.subprocess, "run", side_effect=trial),
            self.assertRaisesRegex(ValueError, "no eligible route"),
        ):
            search.search(self.args)
        ledger = read(self.args.out / "search.json")
        self.assertEqual([row["status"] for row in ledger["trials"]], ["retryable", "training_rejected"])
        self.assertIsNone(ledger["winner"])
        self.assertEqual(ledger["status"], "failed")
