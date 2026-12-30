"""Check one fixed read delay against four independently measured TT bursts."""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.lean_pvt.run import BUILD, HERE, circuit
from surfing.optimized.rates import dump, read_trial, reference
from surfing.tile.trace import edges, payload_sha256, read_raw

EDA = HERE.parents[2]/"wave-eda"
READ = 1520


def window(intervals):
    lower, upper = zip(*intervals)
    start, end = max(lower), min(upper)
    if not start + 20 <= READ <= end - 20:
        raise ValueError(f"{READ} ps lacks a 20 ps guard inside [{start}, {end}]")
    return dict(raw_ps=[start, end], guarded_ps=[start+20, end-20],
                guard_ps=[READ-start, end-READ])


def replay(folder, record, source, q):
    """Check the shifted sample directly, including Q edge attribution."""
    path = folder/"trace.raw"
    if payload_sha256(path) != record["samples_sha256"]:
        raise ValueError(f"Wrong transient in {folder}")
    _, tile = circuit("tt_w095")
    t, v = read_raw(path, source["stop_ps"])
    pins = tile["pins"]
    nodes = ["clk", *pins["q"], *(p for pair in pins["outputs"] for p in pair)]
    marks = {p: edges(t, v[p], tile["supply_v"]/2) for p in nodes}
    trial = read_trial(dict(tile, source=source), t, v, marks, 3, READ-3*520)
    want = [dict(item, time_ps=root+READ) for item, root in
            zip(q, marks["clk"]["rise_ps"], strict=True)]
    if not trial["passed"] or trial["q"] != want:
        raise ValueError(f"Read disagrees with stored windows in {folder}")


def collect(raw=False):
    nominal = json.loads((HERE/"traces/tt_w095.json").read_bytes())
    hot = json.loads((HERE/"traces/tt100.json").read_bytes())
    ocv = json.loads((HERE.parent/"lean_ocv/tt_w095.json").read_bytes())
    witness = json.loads((EDA/"surfing/inset/trim520_witness.json").read_bytes())
    if (hot["temperature_c"] != 100 or hot["source"] != nominal["source"] or
            ocv["nominal"]["samples_sha256"] != nominal["samples_sha256"] or
            ocv["verified_devices_by_mv"] != {"25": 3032, "-25": 3032}):
        raise ValueError("Expected the TT temperature and threshold controls")
    saved, = [r for r in witness["reads"] if r["passed"] and
              520*r["cycles"]+r["shift_ps"] == 1510]
    cases = {}
    for name, record, source, q, folder in [
        ("nominal", nominal, nominal["source"], nominal["q"], BUILD/"tt_w095"),
        ("hot", hot, hot["source"], hot["q"], BUILD/"tt100"),
        ("split", ocv["split"], ocv["source"], ocv["split"]["q"], BUILD.parent/"lean_ocv/tt_w095/split"),
        ("witness", witness, witness["source"], saved["q"], EDA/"build/surfing/inset/trim520_witness"),
    ]:
        if (not record["accepted"] or record["graph_sha256"] != nominal["graph_sha256"] or
                record["includes_sha256"] != nominal["includes_sha256"] or
                record["input_margins"]["data_center_ps"] != 70 or source["period_ps"] != 520):
            raise ValueError(f"Unexpected circuit or failed burst in {name}")
        intervals = []
        for j, (item, word) in enumerate(zip(q, source["words"], strict=True)):
            if item["word"] != reference("tile", word):
                raise ValueError(f"Wrong stored word in {name} at launch {j}")
            root = source["rise_ps"] + j*520
            intervals.append([t-root for t in item["stable_ps"]])
        lead = record["min_lead_ps"] if name == "split" else min(
            o["before_first_old_output_ps"] for o in record["overlap"])
        if lead <= 0:
            raise ValueError(f"No complete overlap in {name}")
        cases[name] = dict(launches=len(q), samples_sha256=record["samples_sha256"],
                           min_lead_ps=lead, **window(intervals))
        if raw:
            replay(folder, record, source, q)
    return dict(period_ps=520, data_offset_ps=70, read_ps=READ,
                **window(c["raw_ps"] for c in cases.values()), cases=cases)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", action="store_true", help="also remeasure all four trace.raw files")
    parser.add_argument("--save", action="store_true", help="remeasure before replacing the archive")
    args = parser.parse_args()
    report = collect(args.raw or args.save)
    archive = HERE/"intersection.json"
    if args.save:
        dump(archive, report)
    elif report != json.loads(archive.read_bytes()):
        raise ValueError("The archived read windows changed")
    print(json.dumps(report, indent=2))
