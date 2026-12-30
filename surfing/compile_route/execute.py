"""Run one generated block under the workspace lock and audit its extraction."""

from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
from tempfile import NamedTemporaryFile
from time import monotonic, sleep

from surfing.wires import build, report

LOCK = build.ROOT / "build/route.lock"
PLATFORM = ("sky130hd.tlef", "sky130hd.vars", "sky130hd.tracks", "sky130hd.rcx_rules")
THREADS = 2
TIMEOUT = 1800
LOCK_TIMEOUT = 3600


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _save(path, state):
    state["updated_utc"] = _now()
    with NamedTemporaryFile("w", dir=path, delete=False) as f:
        json.dump(state, f, indent=2, sort_keys=True)
        f.write("\n")
    os.replace(f.name, path / "execution.json")


@contextmanager
def _exclusive(limit):
    """Use the same advisory lock as the existing flock-based route scripts."""
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    deadline = monotonic() + limit
    with LOCK.open("a") as lock:
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                left = deadline - monotonic()
                if left <= 0:
                    raise TimeoutError("timed out waiting for the shared physical queue")
                sleep(min(.2, left))
        yield lock


class StagnationError(RuntimeError):
    """Detailed routing repeated the same nonempty marker set."""


class DetourError(RuntimeError):
    """A verified global guide exceeded the requested capacitance screen."""


def _passes(log):
    """Associate completed counts with DRT's report numbers, which can skip passes."""
    active = None
    completed = []
    events = r"DRT-0195\]\s+Start (\d+)|DRT-0199\]\s+Number of violations = (\d+)"
    for number, count in re.findall(events, log):
        if number:
            active = int(number)
        else:
            # Some builds emit only the count for the initial iteration.
            implicit = completed[-1][0] + 1 if completed else 0
            completed.append((implicit if active is None else active, int(count)))
            active = None
    return completed, active


def _stagnant(path, passes):
    """Compare completed DRC passes, ignoring report order but retaining multiplicity."""
    log = (path/"openroad.log").read_text(errors="replace")
    completed, active = _passes(log)
    recent = completed[-passes:]
    if len(recent) < passes or len({n for _, n in recent}) != 1 or recent[-1][1] == 0:
        return False
    # A started next pass ensures the preceding reports are complete.
    indices = [index for index, _ in recent]
    if active is None or active <= indices[-1] or indices != sorted(set(indices)) or "ROUTE routed=" in log:
        return False
    reference = None
    for index, count in recent:
        path_i = path/f"drc.rpt-{index}.rpt"
        if not path_i.is_file():
            return False
        markers = path_i.read_text().split("violation type: ")[1:]
        if len(markers) != count or not all("on Layer " in m for m in markers):
            return False
        signature = sorted(m.strip() for m in markers)
        if reference is not None and signature != reference:
            return False
        reference = signature
    return True


def _invoke(path, env, lock, seconds, stagnation=0):
    # Inherit the lock so losing the Python supervisor cannot release the slot
    # beneath a running OpenROAD. The process group includes Tcl exec helpers.
    cmd = [env.get("OPENROAD", "openroad"), "-no_init", "-exit", "-threads", str(THREADS), "route.tcl"]
    with (path/"openroad.log").open("x") as stream:
        proc = subprocess.Popen(cmd, cwd=path, stdout=stream, stderr=subprocess.STDOUT, env=env,
                                start_new_session=True, pass_fds=(lock.fileno(),))
        try:
            if not stagnation:
                return proc.wait(timeout=seconds)
            deadline = monotonic()+seconds
            while True:
                remaining = deadline-monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(cmd, seconds)
                try:
                    return proc.wait(timeout=min(2, remaining))
                except subprocess.TimeoutExpired:
                    if _stagnant(path, stagnation):
                        raise StagnationError(f"unchanged markers across {stagnation} DRC passes")
        except BaseException:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
            except ProcessLookupError:
                proc.wait()
            raise


def metrics(path):
    """Recover routing progress even when a timeout precedes the final DRC file."""
    if not (path/"openroad.log").exists():
        return {}
    log = (path/"openroad.log").read_text(errors="replace")
    completed, _ = _passes(log)
    iterations = [n for _, n in completed]
    memory = re.findall(r"memory = ([0-9.]+) \(MB\)", log)
    congestion = {}
    if "Final congestion report:" in log:
        table = log.rsplit("Final congestion report:", 1)[1].split("\n\n", 1)[0]
        for layer, tracks, used, pct, h, v, extra in re.findall(
                r"^(\w+)\s+(\d+)\s+(\d+)\s+([\d.]+)%\s+(\d+)\s*/\s*(\d+)\s*/\s*(\d+)", table, re.M):
            congestion[layer] = dict(resource=int(tracks), demand=int(used), usage_pct=float(pct),
                                     max_h=int(h), max_v=int(v), overflow=int(extra))
    result = dict(final_congestion=congestion, drc_iterations=iterations,
                  peak_memory_mb=max(map(float, memory), default=None),
                  warnings=Counter(re.findall(r"^\[WARNING ([\w-]+)\]", log, re.M)),
                  errors=re.findall(r"^\[ERROR [^\n]+", log, re.M)[:5])
    marker = path / "drc.rpt"
    if not marker.is_file() and iterations:
        marker = path / f"drc.rpt-{completed[-1][0]}.rpt"
    if marker.is_file():
        body = marker.read_text(errors="replace")
        kinds = Counter(re.findall(r"^violation type: (.+)$", body, re.M))
        layers = Counter(re.findall(r"on Layer (\w+)", body))
        result.update(marker_file=marker.name, marker_count=sum(kinds.values()),
                      marker_types=kinds, marker_layers=layers,
                      marker_sha256=report.digest(marker))
    return result


def _guide_policy(graph):
    if graph.get("topology") == "compiled_registered":
        from . import mixed_guides as repair
    else:
        from . import guides as repair
    return repair


def _ripup_policy(batch):
    if batch:
        try:
            from . import ripup_batch as repair
        except ImportError as error:
            raise RuntimeError(f"--ripup-batch requires SciPy with scipy.optimize.milp ({error})") from error
    else:
        from . import ripup as repair
    return repair


def _verify_guides(path):
    batch = (path/"ripup_batch.py").is_file()
    if batch or (path/"ripup.py").is_file():
        repair = _ripup_policy(batch)
    elif (path/"guide_control.json").is_file():
        from . import feedback as repair
    else:
        repair = _guide_policy(json.loads((path/"graph.json").read_text()))
    return repair.verify(path)


def _stage_files(path, graph, reserve, iteration_reports, guides, custom_tcl, guide_control,
                 drt_iterations, detour_limit_ff, ripup, ripup_batch):
    if any((path/name).exists() for name in ("openroad.log", "execution.json", "inputs.json",
                                            "results.json", "audit.json", "place_only",
                                            "via_in_pin", "spines.tcl", "routed.spef", "routed.def")):
        raise ValueError("select a fresh route directory")
    if any(child.is_symlink() for child in path.iterdir()):
        raise ValueError("generated physical inputs must be ordinary local files")
    if not 0 <= reserve < 1:
        raise ValueError("routing reserve must be in [0, 1)")
    if json.loads((path/"graph.json").read_text()) != json.loads(json.dumps(graph)):
        raise ValueError("in-memory graph differs from graph.json")
    for name, expected in json.loads((path/"preflight.json").read_text())["sha256"].items():
        if Path(name).name != name or report.digest(path/name) != expected:
            raise ValueError(f"changed preflight input {name}")
    # Keep the two-thread, non-randomized (-or_seed -1) default and exact
    # script used by existing controls. Placement coordinates are explicit.
    script = custom_tcl or build.route_script(iteration_reports)
    if drt_iterations is not None:
        if type(drt_iterations) is not int or not 1 <= drt_iterations <= 64:
            raise ValueError("DRT iteration limit must be an integer from 1 through 64")
        # Let the solver return before the wall timeout so Tcl can write
        # the candidate DEF even when residual markers preclude extraction.
        command = "detailed_route -no_pin_access "
        if script.count(command) != 1 or "-droute_end_iter" in script:
            raise ValueError("expected one detailed_route command without an iteration limit")
        script = script.replace(command, command + f"-droute_end_iter {drt_iterations} ")
    if ripup or ripup_batch:
        script = _ripup_policy(ripup_batch).install(path, script)
    elif guide_control is not None:
        from . import feedback as repair
        script = repair.install(path, script, control=Path(guide_control).resolve(strict=True))
    elif guides:
        script = _guide_policy(graph).install(path, script)
    if detour_limit_ff is not None:
        from . import guide_screen
        script = guide_screen.install(path, script, detour_limit_ff)
    build.route(path, graph, inputs_only=True, custom_tcl=script, reserve=reserve)


def _extraction(path, graph):
    log = (path/"openroad.log").read_text()
    if not (path/"drc.rpt").is_file() or (path/"drc.rpt").stat().st_size:
        raise ValueError("missing or nonempty final DRC report")
    if re.findall(r"^ROUTE .*", log, re.M) != ["ROUTE routed=1 drc=0"] or "[ERROR" in log:
        raise ValueError("OpenROAD did not confirm a clean final route")
    if "[WARNING RCX-0111]" in log:
        raise ValueError("OpenRCX skipped a segment of a wire loop")
    if not (path/"routed.def").is_file() or not (path/"routed.spef").is_file():
        raise ValueError("missing routed DEF or SPEF")
    clear = json.loads((path/"clearance.json").read_text())
    if clear["violations_nm"] or clear["instances"] != len(graph["cells"]):
        raise ValueError("failed met2 clearance check")
    # The router may not resize, remove, move or reorient the generated cells.
    def components(file):
        text = (path/file).read_text()
        header, body = text.split("\nCOMPONENTS ", 1)[1].split(";", 1)
        rows = body.split("END COMPONENTS", 1)[0].split(";")
        items = sorted(" ".join(s.split()) for s in rows if s.strip())
        if len(items) != int(header) or len(items) != len(graph["cells"]):
            raise ValueError("wrong DEF component count")
        return items
    if components("placed.def") != components("routed.def"):
        raise ValueError("router changed cell placement or masters")
    # summarize checks all expected SPEF endpoints, units, cap sums and paths.
    return report.summarize(path)


def _load(path):
    return json.loads((path/"execution.json").read_text())


def record_failure(path, reason):
    """Preserve the failed phase and any available router diagnostics."""
    state = _load(path) if (path/"execution.json").exists() else {"phase": "prepare"}
    if state.get("status") != "failed":
        state.update(status="failed", failure_type=type(reason).__name__, error=str(reason),
                     metrics=metrics(path))
        _save(path, state)


def retryable(path):
    """Allow a new placement only after a recognized geometry failure."""
    path = Path(path)
    if not (path/"execution.json").is_file():
        return False
    state = _load(path)
    if state.get("status") != "failed" or state.get("phase") != "openroad":
        return False
    if state.get("failure_type") == "StagnationError":
        return state.get("stagnation", 0) >= 3 and _stagnant(path, state["stagnation"])
    if state.get("failure_type") == "DetourError":
        from . import guide_screen
        return (state.get("exit_code") == guide_screen.REJECT and
                state["screen"]["flagged"] > 0 and
                guide_screen.verify(path, state["detour_limit_ff"]) == state["screen"])
    if (state.get("failure_type") != "ValueError" or not (state.get("exit_code") or 0) > 0):
        return False
    log = (path/"openroad.log").read_text(errors="replace")
    errors = set(re.findall(r"^\[ERROR ([\w-]+)\]", log, re.M))
    if errors:
        # DRT pin accessibility or global-router track overflow.
        return errors <= {"DRT-0073", "DRT-0085", "DRT-0091", "DRT-0423", "DRT-1231", "GRT-0116"}
    result = re.findall(r"^ROUTE routed=(\d+) drc=(\d+)$", log, re.M)
    return len(result) == 1 and result[0] != ("1", "0") and "incomplete routing" in log


def route(path, graph, *, inputs_only=False, reserve=.10, iteration_reports=True,
          timeout=TIMEOUT, lock_timeout=LOCK_TIMEOUT, guides=False, custom_tcl=None, stagnation=0,
          guide_control=None, drt_iterations=None, detour_limit_ff=None, ripup=False, ripup_batch=False):
    """Route in a fresh build directory. Queue and solver bounds are in seconds."""
    path = Path(path).resolve(strict=True)
    if not all(type(n) is int and n > 0 for n in (timeout, lock_timeout)):
        raise ValueError("both timeouts must be positive whole seconds")
    if type(stagnation) is not int or (stagnation and (stagnation < 3 or not iteration_reports)):
        raise ValueError("stagnation requires at least three passes with iteration reports")
    if sum((guides, ripup, ripup_batch, guide_control is not None)) > 1:
        raise ValueError("select only one guide repair policy")
    guides = guides or ripup or ripup_batch or guide_control is not None
    _stage_files(path, graph, reserve, iteration_reports, guides, custom_tcl, guide_control,
                 drt_iterations, detour_limit_ff, ripup, ripup_batch)
    if inputs_only:
        return
    generated = sorted(p for p in path.iterdir() if p.is_file())
    state = dict(version=1, status="running", phase="prepare", started_utc=_now(),
                 timeout_seconds=timeout, lock_timeout_seconds=lock_timeout, threads=THREADS,
                 guides=guides, stagnation=stagnation, order_randomization=False, exit_code=None)
    if drt_iterations is not None:
        state["drt_iterations"] = drt_iterations
    if detour_limit_ff is not None:
        state["detour_limit_ff"] = detour_limit_ff
    if ripup:
        state["ripup"] = True
    if ripup_batch:
        state["ripup_batch"] = True
    start = monotonic()
    try:
        platform = Path(os.environ["SKY130HD"]).resolve(strict=True)
        files = [platform/f for f in PLATFORM] + generated
        inputs = {f.name: report.digest(f) for f in files}
        (path/"inputs.json").write_text(json.dumps(inputs, indent=2)+"\n")
        state.update(phase="queue", input_manifest_sha256=report.digest(path/"inputs.json"))
        _save(path, state)
        env = {**os.environ, "SKY130HD": str(platform), "OMP_NUM_THREADS": str(THREADS),
               "WIRE_PYTHON": sys.executable, "WIRE_ROOT": str(build.ROOT),
               "PYTHONPATH": str(build.ROOT), "PYTHONHASHSEED": "0"}
        with _exclusive(lock_timeout) as lock:
            locked = monotonic()
            state.update(phase="openroad", acquired_utc=_now(), queue_seconds=round(locked-start, 4))
            _save(path, state)
            try:
                if any(report.digest(f) != inputs[f.name] for f in files):
                    raise ValueError("physical inputs changed while queued")
                if stagnation:
                    state["exit_code"] = _invoke(path, env, lock, timeout, stagnation)
                else:
                    state["exit_code"] = _invoke(path, env, lock, timeout)
            finally:
                state.update(openroad_seconds=round(monotonic()-locked, 4), released_utc=_now())
        if (any(report.digest(f) != inputs[f.name] for f in files) or
                report.digest(path/"inputs.json") != state["input_manifest_sha256"]):
            raise ValueError("physical inputs changed while running")
        if detour_limit_ff is not None:
            from . import guide_screen
            if state["exit_code"] in (0, guide_screen.REJECT):
                state["screen"] = guide_screen.verify(path, detour_limit_ff)
                flagged = state["screen"]["flagged"]
                if flagged and state["exit_code"] == guide_screen.REJECT:
                    if guides:
                        state["guide_repair"] = _verify_guides(path)
                    raise DetourError(f"{flagged} long guides exceed the {detour_limit_ff:g} fF detour limit")
                if flagged:
                    raise ValueError("router continued despite a rejected global guide")
        if state["exit_code"]:
            raise ValueError(f"OpenROAD exited {state['exit_code']}, see {path/'openroad.log'}")
        state["phase"] = "extraction"
        state["metrics"] = metrics(path)
        congestion = state["metrics"]["final_congestion"]
        if "Total" not in congestion or any(v["overflow"] for v in congestion.values()):
            raise ValueError("missing congestion report or global routing overflow")
        if guides:
            state["guide_repair"] = _verify_guides(path)
        result = _extraction(path, graph)
        state.update(status="extracted", phase="audit", results_sha256=report.digest(path/"results.json"),
                     routed_nets=result["routed_nets"], sink_pins=result["sink_pins"])
        _save(path, state)
    except BaseException as error:
        state["elapsed_seconds"] = round(monotonic()-start, 4)
        _save(path, state)
        record_failure(path, error)
        raise


def _check_outputs(path, state):
    if "previous_audit" in state:
        previous = state["previous_audit"]
        prior = ("failed_execution.json", "failed_attempts.json")
        if previous["sha256"] != {name: report.digest(path/name) for name in prior}:
            raise ValueError("changed original failure record")
        failed = json.loads((path/prior[0]).read_text())
        if (failed["status"] != "failed" or failed["phase"] != "audit"
                or failed["error"] != previous["error"] or failed["failure_type"] != previous["failure_type"]
                or any(failed[k] != state[k] for k in ("input_manifest_sha256", "results_sha256", "metrics"))):
            raise ValueError("original failure no longer matches this extraction")
    for record in ("inputs", "results"):
        key = "input_manifest_sha256" if record == "inputs" else "results_sha256"
        if report.digest(path/f"{record}.json") != state[key]:
            raise ValueError(f"changed {record}.json")
    inputs = json.loads((path/"inputs.json").read_text())
    result = json.loads((path/"results.json").read_text())
    if not {"graph.json", "cells.lef", "route.tcl", "placement.tcl", *PLATFORM} <= inputs.keys():
        raise ValueError("incomplete input manifest")
    required = {"routed.def", "placed.def", "routed.spef", "rc.json", "sink_r.json", "openroad.log"}
    if not required <= result["sha256"].keys():
        raise ValueError("incomplete output manifest")
    # The PDK may be offline during replay. Its hashes were checked around
    # the OpenROAD call. All build-local inputs and results must still match.
    for manifest in (inputs, result["sha256"]):
        for file, expected in manifest.items():
            if file in PLATFORM:
                continue
            if (Path(file).name != file or not (path/file).is_file()
                    or report.digest(path/file) != expected):
                raise ValueError(f"missing or changed route artifact {file}")
    if (state["version"] != 1 or state["exit_code"] != 0 or state["threads"] != THREADS
            or state["order_randomization"] or state["metrics"] != metrics(path)):
        raise ValueError("execution metadata differs from the routing log")
    if state["guides"]:
        if _verify_guides(path) != state["guide_repair"]:
            raise ValueError("guide repair differs from the recorded policy")
    if "guide_screen.py" in inputs or "screen" in state:
        from . import guide_screen
        if (state["screen"]["flagged"] or
                guide_screen.verify(path, state["detour_limit_ff"]) != state["screen"]):
            raise ValueError("global detour screen differs from the recorded decision")
    if (not result["routed"] or result["router_violations"] != 0
            or state["metrics"]["marker_count"] != 0
            or state["routed_nets"] != result["routed_nets"]
            or state["sink_pins"] != result["sink_pins"]):
        raise ValueError("route result or pin coverage mismatch")


def finish(path):
    """Mark success only after the caller has validated the complete physical graph."""
    state = _load(path)
    if state["status"] != "extracted":
        raise ValueError("missing complete extraction")
    _check_outputs(path, state)
    audit = json.loads((path/"audit.json").read_text())
    if not audit["routed"] or audit["results_sha256"] != state["results_sha256"]:
        raise ValueError("route audit does not match extracted wires")
    state.update(status="passed", phase="complete", audit_sha256=report.digest(path/"audit.json"))
    _save(path, state)


def verify(path):
    """Recheck the execution record without starting OpenROAD or acquiring a lock."""
    if not (path/"execution.json").is_file():
        raise ValueError("no execution record for the requested route")
    state = _load(path)
    if (state.get("status") != "passed" or state.get("phase") != "complete"
            or report.digest(path/"audit.json") != state["audit_sha256"]):
        raise ValueError("incomplete execution or changed final audit")
    _check_outputs(path, state)
