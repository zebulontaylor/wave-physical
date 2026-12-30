"""Shorten the clock high time in the load-selected dot's TT development burst."""

from argparse import ArgumentParser
import gzip
from hashlib import sha256
import json
from pathlib import Path
from struct import iter_unpack

from surfing.boost_power import check, run
from surfing.power_grid.current import integrate

HERE = Path(__file__).resolve().parent
REFERENCE = run.HERE/"evidence"/"drive_challenge"


def read(folder, name):
    row = json.loads((folder / f"{name}.json").read_bytes())
    path = folder / f"{name}.iv.gz"
    check.energy(row, path)
    if row["verdict"] == "pass":
        check.check_pass(row)
    t, amps = zip(*iter_unpack("<dd", gzip.decompress(path.read_bytes())))
    src = row["source"]
    period = src["period_ps"]
    first, count = 3, len(src["words"])
    a, b = (src["rise_ps"] + j*period for j in (first, count))
    occupied = -row["supply_v"] * integrate(t, amps, a, b) / (count-first)
    return row, dict(burst_pj=row["energy_per_launch_pj"], occupied_pj=round(occupied, 6),
                     occupied_mw=round(1000*occupied/period, 6),
                     mean_mw=round(1000*row["energy_pj"]/t[-1], 6),
                     peak_mw=round(-1000*row["supply_v"]*min(amps), 6))


def compare(folder):
    ref, base = read(REFERENCE.parent, REFERENCE.name)
    row, candidate = read(folder, "drive282")
    if (ref["verdict"] != "pass" or row["source"] != dict(ref["source"], high_ps=282)
            or any(row[k] != ref[k] for k in ("includes_sha256", "annotation", "fixed_read_ps",
                                              "corner", "ngspice", "step_ps", "data_offset_ps",
                                              "supply_v", "temperature_c", "ramp_ps"))):
        raise ValueError("inconsistent development burst")
    return dict(default=base, shortened=candidate, verdict=row["verdict"], errors=row["errors"])


def simulate(work, reuse):
    base = run.design("challenge", "drive")
    original = json.loads(REFERENCE.with_suffix(".json").read_bytes())
    if sha256(base["deck"].encode()).hexdigest() != original["deck_sha256"]:
        raise ValueError("different default deck")
    d = run.pvt.duty(base, 415)
    if not reuse:
        run.folded.stage(d, work)
        run.folded.simulate(work)
    result = run.folded.measure(d, work)
    result["fixed_read_ps"] = result.pop("carry_read_ps")
    run.folded.qualify(result)
    row = run.folded.summary(result)
    t, signals = run.read_raw(work/"trace.raw", d["source"]["stop_ps"])
    row.update(energy_pj=result["energy_pj"],
               iv_sha256=run.save_current(work/"drive282.iv.gz", t, signals["i(vdd)"]))
    (work/"drive282.json").write_text(json.dumps(row, indent=2, allow_nan=False)+"\n")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--reuse", action="store_true")
    args = parser.parse_args()
    if args.out:
        simulate(args.out, args.reuse)
    print(json.dumps(compare(args.out or HERE), indent=2))
