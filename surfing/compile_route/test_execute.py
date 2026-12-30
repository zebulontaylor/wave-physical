"""Offline queue, timeout and extraction checks for generated layouts."""

import json
from importlib.util import find_spec
import os
from pathlib import Path
import subprocess
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.compile_route import execute, execution_report, recovery


class Execution(unittest.TestCase):
    def setUp(self):
        td = TemporaryDirectory()
        self.addCleanup(td.cleanup)
        root = Path(td.name)
        self.path = root / "nested output" / "one trial"
        self.path.mkdir(parents=True)
        for name in execute.PLATFORM:
            (root/name).write_text("fixture")
        self.graph = {"cells": {"u": ["inv", {}]}, "counts": {"inv": 1}, "cell_area_um2": 1}
        (self.path/"graph.json").write_text(json.dumps(self.graph))
        (self.path/"preflight.json").write_text('{"sha256": {}}')
        for ctx in (patch.object(execute, "LOCK", root/"queue.lock"),
                    patch.dict(os.environ, SKY130HD=str(root))):
            ctx.start()
            self.addCleanup(ctx.stop)

    def test_inputs_only_needs_no_external_tools_or_queue(self):
        with patch.object(execute, "_invoke") as proc:
            execute.route(self.path, self.graph, inputs_only=True)
        proc.assert_not_called()
        self.assertFalse(execute.LOCK.exists())
        self.assertFalse((self.path/"execution.json").exists())
        self.assertEqual((self.path/"route.tcl").read_text(), execute.build.route_script(True))

    def test_reject_inconsistent_graph_and_reused_directory(self):
        self.assertRaises(ValueError, execute.route, self.path, {}, inputs_only=True)
        self.assertRaises(ValueError, execute.route, self.path, self.graph, timeout=0)
        log = self.path/"openroad.log"
        log.write_text("old log")
        self.assertRaises(ValueError, execute.route, self.path, self.graph)
        self.assertEqual(log.read_text(), "old log")

    def test_ripup_precedes_screen_and_uses_its_own_replay(self):
        from surfing.compile_route import ripup
        for options in (dict(guides=True), dict(guide_control=self.path), dict(ripup_batch=True)):
            with self.assertRaisesRegex(ValueError, "only one guide repair policy"):
                execute.route(self.path, self.graph, inputs_only=True, ripup=True, **options)
        execute.route(self.path, self.graph, inputs_only=True, ripup=True,
                      drt_iterations=32, detour_limit_ff=50)
        script = (self.path/"route.tcl").read_text()
        self.assertLess(script.index("source guides.tcl"), script.index("guide_screen.py"))
        self.assertLess(script.index("guide_screen.py"), script.index("detailed_route -no_pin_access"))
        self.assertIn("-B ripup.py ", (self.path/"guides.tcl").read_text())
        for file in ("ripup.py", "ripup_fit.json"):
            self.assertEqual((self.path/file).read_bytes(), Path(ripup.__file__).with_name(file).read_bytes())
        with patch.object(ripup, "verify", return_value={"groups": 0}) as verify:
            self.assertEqual(execute._verify_guides(self.path), {"groups": 0})
            verify.assert_called_once_with(self.path)
        self.assertFalse(execute.LOCK.exists())

    @unittest.skipUnless(find_spec("scipy"), "joint guide selection requires SciPy")
    def test_batch_policy_takes_precedence_over_shared_ripup_helpers(self):
        from surfing.compile_route import ripup_batch
        execute.route(self.path, self.graph, inputs_only=True, ripup_batch=True)
        self.assertTrue((self.path/"ripup.py").exists())
        self.assertIn("-B ripup_batch.py ", (self.path/"guides.tcl").read_text())
        with patch.object(ripup_batch, "verify", return_value={"groups": 1}) as verify:
            self.assertEqual(execute._verify_guides(self.path), {"groups": 1})
            verify.assert_called_once_with(self.path)

    def test_bounded_queue(self):
        with execute._exclusive(1):
            with self.assertRaises(TimeoutError):
                with execute._exclusive(.02):
                    self.fail("overlapping locks")
        with execute._exclusive(1) as lock:
            self.assertFalse(lock.closed)

    def test_timeout_stops_process_group_and_releases_lock(self):
        with patch.object(subprocess, "Popen") as start, patch.object(os, "killpg") as stop:
            proc = start.return_value
            proc.wait.side_effect = [subprocess.TimeoutExpired("test", 1), -15]
            self.assertRaises(subprocess.TimeoutExpired, execute.route, self.path, self.graph)
            self.assertTrue(start.call_args.kwargs["start_new_session"])
            stop.assert_called_once_with(proc.pid, execute.signal.SIGTERM)
        state = execute._load(self.path)
        self.assertEqual((state["status"], state["phase"]), ("failed", "openroad"))
        self.assertRaises(ValueError, execute.verify, self.path)
        with execute._exclusive(.02):
            pass

    def test_routing_failure_preserves_markers(self):
        def failure(path, env, lock, seconds):
            (path/"openroad.log").write_text(
                "[INFO GRT-0096] Final congestion report:\n"
                "Total 100 55 55.00% 0 / 1 / 2\n\n"
                "[INFO DRT-0199]   Number of violations = 1.\n[ERROR DRT-0030] failure\n")
            (path/"drc.rpt-0.rpt").write_text("violation type: Short\nbbox on Layer met2\n")
            return 6
        with patch.object(execute, "_invoke", side_effect=failure):
            self.assertRaises(ValueError, execute.route, self.path, self.graph)
        state = execute._load(self.path)
        self.assertEqual(state["exit_code"], 6)
        self.assertEqual(state["metrics"]["final_congestion"]["Total"]["overflow"], 2)
        self.assertEqual(state["metrics"]["marker_types"], {"Short": 1})
        self.assertEqual(state["metrics"]["marker_layers"], {"met2": 1})
        self.assertEqual(state["metrics"]["drc_iterations"], [1])
        self.assertRaises(ValueError, execute.finish, self.path)

    def test_stagnation_requires_same_nonempty_markers_on_completed_passes(self):
        log = self.path/"openroad.log"
        header = "[INFO DRT-0199]   Number of violations = 2.\n" * 4
        log.write_text(header)
        short = "violation type: Short\n  srcs: net:t2 net:n3\n  bbox = (5, 6) on Layer met2\n"
        spacing = "violation type: Metal Spacing\n  bbox = (7, 8) on Layer met3\n"
        for i in range(1, 4):
            (self.path/f"drc.rpt-{i}.rpt").write_text(short+spacing)
        self.assertFalse(execute._stagnant(self.path, 3))
        log.write_text(header+"[INFO DRT-0195] Start 4th stubborn tiles iteration.\n")
        last = self.path/"drc.rpt-3.rpt"
        last.write_text(spacing+short)
        self.assertTrue(execute._stagnant(self.path, 3))
        execute._save(self.path, dict(phase="openroad", status="failed", stagnation=3,
                                      failure_type="StagnationError"))
        self.assertTrue(execute.retryable(self.path))
        for body in (spacing+short.replace("t2", "t3"), short, "", spacing+short.replace("5", "8")):
            with self.subTest(body=body):
                last.write_text(body)
                self.assertFalse(execute._stagnant(self.path, 3))
                self.assertFalse(execute.retryable(self.path))

    def test_skipped_router_passes_keep_actual_report_numbers(self):
        log = self.path/"openroad.log"
        short = "violation type: Short\n  srcs: net:t2 net:n3\n  bbox = (5, 6) on Layer met2\n"
        text = ""
        for index in (10, 11, 15):
            text += f"[INFO DRT-0195] Start {index}th optimization iteration.\n"
            text += "[INFO DRT-0199]   Number of violations = 1.\n"
            (self.path/f"drc.rpt-{index}.rpt").write_text(short)
        log.write_text(text)
        self.assertFalse(execute._stagnant(self.path, 3))
        log.write_text(text + "[INFO DRT-0195] Start 16th stubborn tiles iteration.\n")
        self.assertTrue(execute._stagnant(self.path, 3))
        metrics = execute.metrics(self.path)
        self.assertEqual(metrics["drc_iterations"], [1, 1, 1])
        self.assertEqual(metrics["marker_file"], "drc.rpt-15.rpt")
        (self.path/"drc.rpt-15.rpt").write_text(short.replace("t2", "t4"))
        self.assertFalse(execute._stagnant(self.path, 3))

    def test_iteration_limit_preserves_def_before_extraction_guard(self):
        for value in (False, 0, 65, 1.5):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "iteration limit"):
                execute.route(self.path, self.graph, inputs_only=True, drt_iterations=value)
        execute.route(self.path, self.graph, inputs_only=True, drt_iterations=24)
        script = (self.path/"route.tcl").read_text()
        self.assertEqual(script.count("-droute_end_iter 24 "), 1)
        self.assertLess(script.index("write_def routed.def"), script.index('error "incomplete routing"'))
        self.assertLess(script.index('error "incomplete routing"'), script.index("extract_parasitics"))

    def test_stagnation_watch_requires_reports(self):
        for n in (-1, 1, 2, 3.0, False):
            self.assertRaises(ValueError, execute.route, self.path, self.graph, stagnation=n)
        self.assertRaises(ValueError, execute.route, self.path, self.graph,
                          stagnation=4, iteration_reports=False)
        with patch.object(subprocess, "Popen") as start, patch.object(os, "killpg") as stop, \
                patch.object(execute, "_stagnant", return_value=True):
            proc = start.return_value
            proc.wait.side_effect = [subprocess.TimeoutExpired("test", 2), -15]
            self.assertRaises(execute.StagnationError, execute.route, self.path, self.graph, stagnation=3)
            stop.assert_called_once_with(proc.pid, execute.signal.SIGTERM)
        self.assertEqual(execute._load(self.path)["failure_type"], "StagnationError")

    def test_retry_only_for_recognized_geometry_failures(self):
        state = dict(status="failed", phase="openroad", failure_type="ValueError", exit_code=1)
        execute._save(self.path, state)
        log = self.path/"openroad.log"
        for text, expected in (
            ("[ERROR GRT-0116] routing congestion", True),
            ("[ERROR DRT-0085] unavailable access", True),
            ("[ERROR GRT-0116] congestion\n[ERROR STA-1149] invalid Liberty", False),
            ("ROUTE routed=1 drc=2\nError: route.tcl, 63 incomplete routing", True),
            ("ROUTE routed=1 drc=0\nError: route.tcl, 63 incomplete routing", False),
            ("[ERROR STA-1149] invalid Liberty", False),
        ):
            log.write_text(text)
            self.assertEqual(execute.retryable(self.path), expected)
        log.write_text("[ERROR DRT-0073] pin access")
        for key, value in [("exit_code", -15), ("status", "passed"), ("phase", "extraction"),
                           ("failure_type", "TimeoutExpired")]:
            execute._save(self.path, state | {key: value})
            self.assertFalse(execute.retryable(self.path))

    def test_stop_before_reduction_on_invalid_physical_results(self):
        files = {
            "openroad.log": "ROUTE routed=1 drc=0\n", "drc.rpt": "", "routed.spef": "",
            "clearance.json": '{"violations_nm": {}, "instances": 1}',
            "placed.def": "\nCOMPONENTS 1 ;\n - u inv + FIXED ( 0 0 ) N ;\nEND COMPONENTS\n"}
        files["routed.def"] = files["placed.def"]
        for name, content in files.items():
            (self.path/name).write_text(content)
        with patch.object(execute.report, "summarize") as reduce:
            for name, bad in (("openroad.log", "ROUTE routed=1 drc=2"),
                              ("drc.rpt", "violation type: Short"),
                              ("routed.def", files["placed.def"].replace("inv", "buf")),
                              ("openroad.log", files["openroad.log"]+"[WARNING RCX-0111] loop")):
                with self.subTest(file=name):
                    (self.path/name).write_text(bad)
                    self.assertRaises(ValueError, execute._extraction, self.path, self.graph)
                    (self.path/name).write_text(files[name])
            reduce.assert_not_called()
            execute._extraction(self.path, self.graph)
            reduce.assert_called_once_with(self.path)


class Evidence(unittest.TestCase):
    def test_spread_dot_archive_replays_extraction(self):
        from surfing.compile_route import detours, guide_screen, route
        root = Path(__file__).resolve().parent
        evidence = root/"evidence"
        data = evidence/"routes"
        name = "dot4_tx2_spread"
        with TemporaryDirectory() as tmp, tarfile.open(data/f"{name}.tar.xz") as archive:
            path = Path(tmp)/name
            path.mkdir()
            for entry in archive:
                if entry.isdir():
                    continue
                self.assertTrue(entry.isfile())
                self.assertEqual(Path(entry.name).parent, Path(name))
                (path/Path(entry.name).name).write_bytes(archive.extractfile(entry).read())
            for local, suffix in (("audit", ""), ("execution", "_execution")):
                self.assertEqual((path/f"{local}.json").read_bytes(),
                                 (data/f"{name}{suffix}.json").read_bytes())
            trace = execution_report.trace(path)
            self.assertEqual(trace, json.loads((evidence/f"executions/{name}.json").read_text())[name])
            self.assertEqual(detours.report(path)[0], json.loads((data/f"{name}_detours.json").read_text()))
            screen = guide_screen.predict(path, 50, compare=True)
            self.assertEqual(screen, json.loads((data/f"{name}_screen.json").read_text()))
            self.assertEqual(screen["outcome"]["leaf"]["misses"], ["p0_1_l0"])
            replay = route.check_hardware(path, evidence/"partition/dot4_wave.json",
                                          root.parent/"compile_dot/dot4_wave_holdout.hex")
            self.assertTrue(replay["coupled"])

    def test_progress_requires_no_completed_route_or_lock(self):
        with TemporaryDirectory() as tmp, patch.object(execute, "_exclusive") as lock:
            root = Path(tmp)/"layout"
            folder = root/"attempts/2/layout"
            folder.mkdir(parents=True)
            step = dict(directory="attempts/2/layout", recipe={"seed": 38})
            (root/"attempts.json").write_text(json.dumps({
                "budget": 3, "status": "running", "attempts": [{}, step]}))
            execute._save(folder, dict(status="running", phase="openroad",
                                      acquired_utc="2026-01-01T23:59:00+00:00", timeout_seconds=95))
            (folder/"openroad.log").write_text(
                "[INFO GRT-0000] setup\n[INFO DRT-0165] Start pin access.\n"
                "[INFO DRT-0199] Number of violations = 37.\n"
                "[INFO DRT-0195] Start 1st optimization iteration.\n"
                "    Completing 50% with 9 violations.\n")
            result = execution_report.progress(root)
            self.assertFalse(result["verified"])
            self.assertEqual(result["attempt"], 2)
            self.assertEqual(result["last_stage"], "detailed_route")
            self.assertEqual(result["completed_pass_markers"], [37])
            self.assertEqual(result["solver_deadline_utc"], "2026-01-02T00:00:35+00:00")
            lock.assert_not_called()

    def test_marker_diagnosis(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path/"graph.json").write_text(json.dumps(dict(nets={"n2": {}, "p0_1_l0": {}})))
            (path/"drc.rpt").write_text(
                "violation type: Short\n  srcs: net:n2 net:p0_1_l0\n"
                "  bbox = (62.200, 82.145) - (63.000, 83.201) on Layer met2\n"
                "violation type: Metal Spacing\n  srcs: inst:xg1 net:VSS\n"
                "  bbox = (60.101, 80.00) - (61.00, 80.290) on Layer met3\n")
            m = dict(marker_count=2, marker_file="drc.rpt")
            r = execution_report.hotspots(path, m)
            self.assertEqual(r["terminals"], {"data/leaf": 1, "cell/power": 1})
            self.assertEqual(r["rules"], {"met2 Short": 1, "met3 Metal Spacing": 1})
            self.assertEqual(r["bins"], [dict(x_um=60, y_um=80, count=2)])

    def test_trace_requires_full_unmodified_history(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"trial"

            def attempt(folder, recipe):
                folder.mkdir(parents=True)
                (folder/"graph.json").write_text(str(recipe.seed))
                if recipe.seed == 37:
                    raise recovery.NoFit("too few sites")
                (folder/"openroad.log").write_text("[ERROR GRT-0116] congestion\n")
                state = dict(status="failed", phase="openroad", failure_type="ValueError",
                             exit_code=1, metrics=execute.metrics(folder))
                (folder/"execution.json").write_text(json.dumps(state))
                raise ValueError("overflow")

            self.assertRaises(ValueError, recovery.recover, path, recovery.Recipe(), 2, attempt)
            record = execution_report.trace(path)
            self.assertEqual(record["status"], "failed")
            self.assertEqual([a["recipe"]["seed"] for a in record["attempts"]], [37, 38])
            self.assertTrue(all(a["retryable"] for a in record["attempts"]))
            (path/"attempts/2/trial/openroad.log").write_text("modified")
            self.assertRaises(ValueError, execution_report.trace, path)

    def test_controlled_route_experiment(self):
        cases = json.loads(Path(__file__).with_name("execution_evidence.json").read_text())
        self.assertEqual(set(cases), {"small_hd_wave", "add8_wave"})
        for name, case in cases.items():
            with self.subTest(name=name):
                self.assertTrue(set(execute.PLATFORM) <= set(case["frozen_sha256"]))
                trials = case["trials"]
                self.assertEqual(set(trials), {"base", "guides", "placement", "both"})
                for k, sample in trials.items():
                    self.assertEqual(sample["status"], "passed")
                    self.assertEqual(sample["marker_count"], 0)
                    self.assertEqual(sample["drc_iterations"][-1], 0)
                    self.assertEqual(sample["final_congestion"]["Total"]["overflow"], 0)
                    self.assertEqual(sample["sink_pins"], trials["base"]["sink_pins"])
                    self.assertEqual(sample["routed_nets"], trials["base"]["routed_nets"])
                    self.assertEqual(sample["guides"], k in {"guides", "both"})
                for a, b in (("base", "guides"), ("placement", "both")):
                    self.assertEqual(trials[a]["placement_sha256"], trials[b]["placement_sha256"])
                    self.assertNotEqual(trials[a]["script_sha256"], trials[b]["script_sha256"])
                for a, b in (("base", "placement"), ("guides", "both")):
                    self.assertEqual(trials[a]["script_sha256"], trials[b]["script_sha256"])
                    self.assertNotEqual(trials[a]["placement_sha256"], trials[b]["placement_sha256"])

    def test_archived_recovery_stops_at_time_limit(self):
        folder = Path(__file__).parent/"evidence/executions"
        trial = json.loads((folder/"dot4_wave.json").read_text())["dot4_wave"]
        self.assertEqual(trial["status"], "failed")
        first, last = trial["attempts"]
        self.assertEqual(last["recipe"], vars(recovery.step(recovery.Recipe(**first["recipe"]), 1)))
        self.assertTrue(first["retryable"])
        self.assertEqual(first["metrics"]["final_congestion"]["Total"]["overflow"], 4)
        self.assertEqual(last["metrics"]["final_congestion"]["Total"]["overflow"], 0)
        self.assertEqual(last["failure_type"], "TimeoutExpired")
        self.assertFalse(last["retryable"])
        self.assertGreaterEqual(last["openroad_seconds"], last["timeout_seconds"])
        self.assertEqual(last["metrics"]["drc_iterations"][-1], 163)
        for key in ("rules", "terminals"):
            self.assertEqual(sum(last["hotspots"][key].values()), last["metrics"]["marker_count"])
        self.assertNotIn("spef_sha256", last)


if __name__ == "__main__":
    unittest.main()
