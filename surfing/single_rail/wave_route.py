"""Reserve routing tracks on critical pulse leaves and data paths.

Pass a JSON plan to route.py with --wave-route. The plan binds mapped_sha256
to mapped.v. Optional pulse_pairs and data_nets limit the number of E/FAST
pairs and data nets, respectively. A reference names an audited route
directory for the same design. Without it, the first timing pass uses ideal
wires. relay_weights assigns positive priorities by relay instance name.
"""

from collections import defaultdict
import json
import math
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from ..wires.report import digest, extract
from . import pulse_schedule, route
from .map import RELAY, TT
from .schedule import _parse


# SKY130 HD default wire widths and the requested spacings in nm.
RULE_NM = {
    "li1": (170, 170),
    "met1": (140, 280),
    "met2": (140, 420),
    "met3": (300, 600),
    "met4": (300, 900),
    "met5": (1600, 1600),
}


def _reference(folder, plan, liberty):
    if "reference" not in plan:
        return None, {}
    ref = Path(plan["reference"])
    if not ref.is_absolute():
        raise ValueError("reference must be the absolute path to a route directory")
    summary = json.loads((ref / "summary.json").read_text())
    if (summary["routed"] is not True or summary["drc"] or summary["antennas"]
            or summary["platform_sha256"][TT] != digest(liberty)):
        raise ValueError("Expected a clean reference route at the same TT corner")
    inputs = ("mapped.v", "design.json", "fast.lef", "fast.lib", "pulse_relay.spice")
    for name in (*inputs, "design.spef", "nets.json", "rc.json", "placement.json"):
        if digest(ref / name) != summary["sha256"][name]:
            raise ValueError(f"Changed reference input {name}")
        if name in inputs:
            if digest(folder / name) != summary["sha256"][name]:
                raise ValueError(f"Reference {name} differs from the target")
    nets = json.loads((ref / "nets.json").read_text())
    rc, _ = extract((ref / "design.spef").read_text(), nets)
    if rc != json.loads((ref / "rc.json").read_text()):
        raise ValueError("Reference RC differs from extracted SPEF")
    return ref / "design.spef", rc


def _data_paths(report, relays, mode, sense):
    """Keep only the data cone after the previous relay's X, or from a port."""
    paths = {}
    for check in json.loads(report)["checks"]:
        name, pin = check["endpoint"].split("/")
        if name not in relays or name in paths or pin != "D" or check["path_type"] != sense:
            raise ValueError(f"Unexpected timing path to {check['endpoint']}")
        rows = check["source_path"]
        if rows[-1]["net"] != relays[name]["pins"]["D"]:
            raise ValueError(f"Wrong data net for {name}")
        start = 0
        for index, row in enumerate(rows):
            if row["cell"] == RELAY and row["pin"].endswith("/X"):
                start = index
        if relays[name]["stage"]:
            if not start or not rows[start - 1]["pin"].endswith("/" + mode):
                raise ValueError(f"Expected {mode} launch for {name}")
        elif start:
            raise ValueError(f"Unexpected relay launch for {name}")
        paths[name] = list(dict.fromkeys(row["net"] for row in rows[start:] if "net" in row))
    if paths.keys() != relays.keys():
        raise ValueError(f"Missing {mode} {sense} paths to {sorted(relays.keys() - paths.keys())}")
    return paths


def _profile(folder, design, relays, liberty, spef):
    """Time both launches and preserve the actual nets on each extremal D path."""
    with TemporaryDirectory() as tmp:
        proxy = Path(tmp) / "proxy.lib"
        proxy.write_text(pulse_schedule._proxy((1.4, 1.4, 3.4), 60))
        env = dict(os.environ, SR_LIB=str(liberty), SR_PROXY=str(proxy),
                   SR_SPEF=str(spef) if spef else "", SR_PATHS=tmp,
                   SR_ROOTS=" ".join(design["phases"] + design["evaluates"]),
                   SR_RELAYS=" ".join(relays))
        run = subprocess.run(["sta", "-no_init", "-exit", "/dev/stdin"], cwd=folder,
                             env=env, text=True, input="source wave_route.tcl\nwave_route_profile\n",
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if run.returncode or "Error:" in run.stdout or "Warning:" in run.stdout:
            raise ValueError(run.stdout[:2000])
        if spef:
            pulse_schedule.check_annotation(run.stdout, design)
        evaluate, reset = run.stdout.split("mode FAST")
        evaluate, reset = _parse(evaluate), _parse(reset)
        paths = {(mode, sense): _data_paths((Path(tmp) / f"{mode}.{sense}.json").read_text(),
                                            relays, mode, sense)
                 for mode in ("E", "FAST") for sense in ("min", "max")}

    profile = {}
    for name, cell in relays.items():
        d = [name + "/D"]
        e = pulse_schedule._clock([name + "/E"], evaluate)
        fast = pulse_schedule._clock([name + "/FAST"], reset)
        first, settled = pulse_schedule._window(d, evaluate)
        reset_first, reset_settled = pulse_schedule._window(d, reset)
        # A later bank's hold limit follows the preceding FAST reset.
        hold_mode = "FAST" if cell["stage"] else "E"
        profile[name] = dict(
            setup_ps=settled - e["opening"],
            hold_ps=e["closing"] - (reset_first if cell["stage"] else first),
            clear_ps=reset_settled - e["opening"],
            lead_ps=fast["rise_late"] - e["rise_early"],
            tail_ps=e["closing"] - fast["fall_early"],
            eval_ps=e["rise_late"], fast_ps=fast["rise_late"],
            setup_path=paths["E", "max"][name], hold_path=paths[hold_mode, "min"][name],
            clear_path=paths["FAST", "max"][name],
        )
    return profile


def _select(relays, profile, rc, weights, pairs, data):
    """Score the bank limits and exclude each worst hold endpoint's min path.

    OpenSTA reports one earliest path per D. Slew can move the window limit
    to another transition, so this exclusion is a ranking heuristic.
    """
    banks = defaultdict(list)
    for name, cell in relays.items():
        banks[cell["stage"]].append(name)
    pulse = defaultdict(float)
    late = defaultdict(float)
    protected = set()
    for stage, names in banks.items():
        keys = ["setup_ps", "hold_ps", "lead_ps", "tail_ps"]
        if stage:
            keys.append("clear_ps")
        worst = {k: max(profile[n][k] for n in names) for k in keys}
        for name in names:
            row = profile[name]
            weight = weights.get(name, 1)
            # A relay 100 ps inside the bank limit gets half the priority.
            priority = {k: weight * 100 / (100 + worst[k] - row[k]) for k in keys}
            pins = relays[name]["pins"]
            pair = (pins["E"], pins["FAST"])
            pulse[pair] += max(priority[k] for k in ("lead_ps", "tail_ps", "hold_ps"))
            if row["hold_ps"] == worst["hold_ps"]:
                protected.update(row["hold_path"])
            for key in ("setup", "clear") if stage else ("setup",):
                for net in row[key + "_path"]:
                    late[net] += priority[key + "_ps"]

    # Extra spacing targets coupling. With ideal wires, rank by path use alone.
    def burden(net):
        return rc[net]["coupling_ff"] if rc else 1

    def pair_score(pair):
        return -pulse[pair] * sum(burden(n) for n in pair), pair

    chosen_pairs = sorted(pulse, key=pair_score)[:pairs]
    candidates = late.keys() - protected
    chosen_data = sorted(candidates, key=lambda n: (-late[n] * burden(n), n))[:data]
    return dict(pulse_pairs=[list(pair) for pair in chosen_pairs], data_nets=chosen_data,
                protected_hold_nets=sorted(protected))


def _selected(selection):
    return sorted(set(selection["data_nets"]).union(*selection["pulse_pairs"]))


def prepare(folder, design):
    plan = json.loads((folder / "wave_route.json").read_text())
    if set(plan) - {"mapped_sha256", "pulse_pairs", "data_nets", "relay_weights", "reference"}:
        raise ValueError("Unknown wave route option")
    mapped = digest(folder / "mapped.v")
    if plan.get("mapped_sha256") != mapped or design["sha256"]["mapped.v"] != mapped:
        raise ValueError("Wave route plan does not match mapped.v")
    relays = {c["name"]: c for c in design["cells"] if c["type"] == RELAY}
    if (not relays or not design.get("evaluates")
            or len(design["evaluates"]) != len(design["phases"])
            or {c["stage"] for c in relays.values()} != set(range(len(design["phases"])))):
        raise ValueError("Wave routing requires separate E and FAST pulse trees")
    pairs, data = plan.get("pulse_pairs", 2), plan.get("data_nets", 8)
    if any(type(n) is not int or n < 0 for n in (pairs, data)) or not (pairs or data):
        raise ValueError("Use nonnegative routing budgets and select at least one net")
    weights = plan.get("relay_weights", {})
    if (not isinstance(weights, dict) or weights.keys() - relays.keys()
            or any(type(w) not in (float, int) or not math.isfinite(w) or w <= 0
                   for w in weights.values())):
        raise ValueError("Expected positive weights on mapped relays")
    liberty = Path(os.getenv("SKY130HD", route.OPENROAD / "test/sky130hd")).resolve() / TT
    spef, rc = _reference(folder, plan, liberty)
    profile = _profile(folder, design, relays, liberty, spef)
    selection = _select(relays, profile, rc, weights, pairs, data)
    nets = _selected(selection)
    if not nets or any(not re.fullmatch(r"\w+", net) for net in nets):
        raise ValueError("Expected selected signal nets with simple mapped names")
    (folder / "wave_route.ndr").write_text("".join(
        f"{layer} {width / 1000} {spacing / 1000}\n"
        for layer, (width, spacing) in RULE_NM.items()))
    (folder / "wave_route.nets").write_text("".join(net + "\n" for net in nets))
    route.write_json(folder / "wave_route_profile.json", dict(
        selection=selection, before=profile, tt_sha256=digest(liberty),
        reference_spef_sha256=digest(spef) if spef else None,
        reference_placement_sha256=digest(spef.with_name("placement.json")) if spef else None,
        reference_rc={net: rc[net] for net in nets} if rc else {},
    ))


def _check_rules(def_text, selected):
    """Check the final DEF after detailed routing and filler placement."""
    units = re.search(r"^UNITS DISTANCE MICRONS (\d+) ;", def_text, re.M)
    rule = re.search(r"^NONDEFAULTRULES 1 ;\s+- wave_spacing\s+(.*?);", def_text, re.M | re.S)
    if not units or not rule:
        raise ValueError("Missing wave spacing rule or DEF units")
    dbu = int(units[1])
    layers = re.findall(r"\+ LAYER (\w+) WIDTH (\d+) SPACING (\d+)", rule[1])
    actual = {layer: (int(width) * 1000, int(space) * 1000)
              for layer, width, space in layers}
    expected = {layer: (width * dbu, space * dbu) for layer, (width, space) in RULE_NM.items()}
    if len(layers) != len(expected) or actual != expected:
        raise ValueError("Wave spacing dimensions differ from the routing plan")
    sections = re.findall(r"^NETS \d+ ;\n(.*?)^END NETS", def_text, re.M | re.S)
    if len(sections) != 1:
        raise ValueError("Missing routed DEF nets")
    assigned = set()
    for net, body in re.findall(r"^\s*- (\S+)(.*?);", sections[0], re.M | re.S):
        if re.search(r"\+ NONDEFAULTRULE wave_spacing\b", body):
            if net in assigned or "+ ROUTED" not in body:
                raise ValueError(f"Invalid wave route for {net}")
            assigned.add(net)
    if not selected or assigned != set(selected):
        raise ValueError("Wave spacing rules differ from the selected nets")


def _check_tracks(log, selected):
    """Check the track cost the global router charged on each routing layer."""
    charges = re.findall(r"^Net: (\w+) NDR cost in (\w+) \(float/int\): [\d.]+/(\d+)", log, re.M)
    tracks = {"met1": "2", "met2": "2", "met3": "2", "met4": "2", "met5": "1"}
    expected = {(net, layer, cost) for net in selected for layer, cost in tracks.items()}
    if set(charges) != expected:
        raise ValueError("Global routing track costs differ from the selected nets")


def audit(folder):
    """Run after the ordinary pin, supply, routing and full-SPEF audits."""
    result = json.loads((folder / "wave_route_profile.json").read_text())
    nets = _selected(result["selection"])
    if nets != (folder / "wave_route.nets").read_text().splitlines():
        raise ValueError("Changed wave routing selection")
    _check_rules((folder / "design.def").read_text(), nets)
    _check_tracks((folder / "route.log").read_text(), nets)
    rc = json.loads((folder / "rc.json").read_text())
    design = json.loads((folder / "design.json").read_text())
    relays = {c["name"]: c for c in design["cells"] if c["type"] == RELAY}
    liberty = Path(os.getenv("SKY130HD", route.OPENROAD / "test/sky130hd")).resolve() / TT
    if digest(liberty) != result["tt_sha256"]:
        raise ValueError("TT library changed during wave routing")
    result["after"] = _profile(folder, design, relays, liberty, folder / "design.spef")
    result["routed_rc"] = {net: rc[net] for net in nets}
    route.write_json(folder / "wave_route_report.json", result)
    return dict(rule="wave_spacing", selected_nets=len(nets),
                pulse_pairs=len(result["selection"]["pulse_pairs"]),
                data_nets=len(result["selection"]["data_nets"]), report="wave_route_report.json")
