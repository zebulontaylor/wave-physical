"""Replay the dot4 timing probe and independent burst on the frozen P30 route.

Run from wave-physical. Use --check for the saved evidence, --replay OUT for
two fresh transients or --replay OUT --measure-only to recheck their samples.
"""

import argparse
import json
from pathlib import Path

from surfing.wires.report import digest

from . import check as checker, generic_evidence, generic_probe_evidence, qualification


P30 = qualification.FOLDER / "short1220e116.json"
REPORT = generic_evidence.FOLDER / "probe/p30_probe.json"
P30_SHA256 = "649e43a3a33a266349d08810f5d5bfebe7f7abd6d5d70323f0000c2b6d865a0c"
SELECTION_SHA256 = "e1d0a416f9b157f539395bd61f93e5f9bd5005576cbd347a7bf4f79e1e9a2526"
ROLES = ("probe", "independent")


def _inputs():
    """Check the original arithmetic proof, coupled route and selected inputs."""
    q = qualification
    q._require(digest(P30) == P30_SHA256, "changed P30 trial")
    baseline = q.read(P30)
    q._require(baseline["marker"] == 30 and baseline["overall_verdict"] == "pass"
               and baseline["schedule"]["period_ps"] == 1220 and baseline["read_ps"] == 2925.799,
               "expected the qualified P30 schedule and fixed read")
    selection = generic_probe_evidence.check(generic_evidence.FOLDER, "dot4")
    q._require(selection["selection_sha256"] == SELECTION_SHA256, "changed dot4 selection")
    streams = {role: selection[role + "_words"] for role in ROLES}
    used = {int(word, 16) for burst in [*(baseline[role] for role in q.ROLES),
                                         *baseline["stress"].values()]
            for word in burst["input_words"]}
    words = [word for stream in streams.values() for word in stream]
    q._require(all(len(stream) == 8 for stream in streams.values()) and len(set(words)) == 16
               and all(type(word) is int and 0 <= word < 1 << 32 for word in words)
               and not used.intersection(words), "expected 16 new unsigned dot4 operands")
    return baseline, streams


def _record(baseline, streams, bursts):
    """Keep signed D windows even when the sampled output matches the reference."""
    q = qualification
    q._require(bursts.keys() == streams.keys(), "expected both fixed-read bursts")
    hashes = baseline["route"]["sha256"]
    for role, words in streams.items():
        burst = bursts[role]
        q._require(burst["words"] == words and burst["route_sha256"] == hashes,
                   f"{role} changed inputs or route")
        q._burst(baseline, role, burst, burst["leaf_measurements"],
                 [(word, checker.dot4(word)) for word in words])
        q._require(len(burst["observed_words"]) == len(words)
                   and (burst["verdict"] == "pass") == (not burst["errors"]),
                   f"inconsistent fixed-read result in {role}")
    for key in ("samples_sha256", "meta_sha256"):
        q._require(len({burst[key] for burst in bursts.values()}) == len(ROLES),
                   f"reused {key} across bursts")
    result = dict(p30_sha256=P30_SHA256, archive_sha256=baseline["archive_sha256"],
                  mapped_sha256=hashes["mapped.v"], spef_sha256=hashes["design.spef"],
                  schedule_sha256=q._hash(baseline["schedule"]), selection_sha256=SELECTION_SHA256,
                  period_ps=baseline["schedule"]["period_ps"], read_ps=baseline["read_ps"],
                  launches=sum(burst["launches"] for burst in bursts.values()),
                  passed=all(burst["verdict"] == "pass" for burst in bursts.values()),
                  bursts=bursts)
    result["manifest_sha256"] = q._hash(result)
    return result


def check(path=REPORT):
    """Verify the published measurements against the two source archives offline."""
    saved = json.loads(Path(path).read_text())
    baseline, streams = _inputs()
    qualification._require(saved == _record(baseline, streams, saved["bursts"]),
                           "changed P30 probe report or provenance")
    return saved


def replay(out, *, measure_only=False):
    """Run both bursts with the archived read even if the first misses a guard."""
    baseline, streams = _inputs()
    out = Path(out)
    if not measure_only:
        out.mkdir(parents=True)
    bursts = {}
    with qualification._unpack(P30.parent / baseline["archive"]) as variant:
        for role, words in streams.items():
            burst, leaves = qualification._measure(
                variant, baseline["schedule"], out / role, words, baseline["read_ps"],
                measure_only=measure_only, directed=True)
            bursts[role] = dict(burst, leaf_measurements=leaves)
    result = _record(baseline, streams, bursts)
    path = out / REPORT.name
    if measure_only:
        qualification._require(result == json.loads(path.read_text()), "changed replay measurements")
    else:
        with path.open("x") as stream:
            json.dump(result, stream, indent=2, sort_keys=True, allow_nan=False)
            stream.write("\n")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--replay", type=Path, metavar="OUT")
    parser.add_argument("--measure-only", action="store_true")
    args = parser.parse_args()
    if args.measure_only and not args.replay:
        parser.error("--measure-only requires --replay")
    result = check() if args.check else replay(args.replay, measure_only=args.measure_only)
    for role in ROLES:
        burst = result["bursts"][role]
        print(role, burst["verdict"], burst["launches"], "launches", burst["errors"])
    return int(not args.check and not result["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
