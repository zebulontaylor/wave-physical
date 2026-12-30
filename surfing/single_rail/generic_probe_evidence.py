"""Audit the separate timing-probe experiment against its proved route."""

from hashlib import sha256
import json
from pathlib import Path

from . import generic_bench, generic_probe, generic_probe_tune, generic_vectors, qualification
from . import generic_evidence as evidence


def _vectors(selection, design, hashes):
    """Regenerate the pool and unseen words without the timing library."""
    width = len(design["inputs"])
    ordinary = generic_vectors.word_bursts(width)
    pool = list(generic_probe.pool(width))
    words = selection["words"]
    probe = words["probe"]
    tag = "cold single-rail TT " + hashes["design.spef"]
    seed = int.from_bytes(sha256(tag.encode()).digest()[:8], "big")
    excluded = set(pool).union(*ordinary.values())
    independent = generic_vectors._draw(width, seed, excluded)
    evidence._require(pool == selection["pool"] and seed == selection["independent_seed"]
                      and words["independent"] == independent and len(set(probe)) == len(probe) == 8
                      and set(probe) <= set(pool)
                      and all(words[role] == ordinary[role] for role in ("training", "fresh"))
                      and words.keys() == {"training", "fresh", "probe", "independent"},
                      "changed probe pool, calibration words or independent seed")
    return {role: list(zip(values, generic_vectors.results(design, values), strict=True))
            for role, values in words.items()}


def _bursts(top, candidate, out, prefix, results, schedule, vectors, roles, files):
    publishing = files is not None
    evidence._require(set(results) == set(roles[:len(results)]), f"{top}: incomplete {prefix} sequence")
    read = None
    for role in roles[:len(results)]:
        folder = out / prefix / role if publishing else out / f"{prefix}_{role}"
        if publishing:
            for name in ("meta.json", "results.json"):
                files[f"{prefix}_{role}_{name}"] = folder / name
        result = evidence._burst(candidate, top, folder, schedule, vectors[role], read, publishing=publishing)
        evidence._require(result == results[role], f"{top}: changed {prefix} {role} burst")
        if role == "training":
            read = result["read_ps"]
        if prefix == "verified" and not result["passed"]:
            evidence._require(role == roles[len(results) - 1], f"{top}: continued after a frozen failure")
    return read


def _audit(top, candidate, out, files=None):
    publishing = files is not None
    read, digest = evidence._read, evidence.digest
    report = read(out / "summary.json")
    design = read(candidate / "design.json")
    route = read(candidate / "route/summary.json")
    hashes = route["sha256"]
    selection = read(out / "selection.json")
    evidence._require(report["route_sha256"] == hashes and report["proof_sha256"] == digest(candidate / "proof.json")
                      and report["selection_sha256"] == digest(out / "selection.json")
                      and report["independent_seed"] == selection["independent_seed"]
                      and report["calibration_roles"] == list(generic_probe_tune.ROLES),
                      f"{top}: stale probe inputs")
    vectors = _vectors(selection, design, hashes)
    seed = out / ("seed/schedule.json" if publishing else "seed_schedule.json")
    evidence._require(report["seed_schedule_sha256"] == digest(seed), "changed probe seed schedule")
    if publishing:
        files.update({"summary.json": out / "summary.json", "selection.json": out / "selection.json",
                      "seed_schedule.json": seed})
    _bursts(top, candidate, out, "seed", report["calibration"], read(seed),
            vectors, generic_probe_tune.ROLES, files)
    final = report["bursts"]
    if "schedule" in report:
        schedule = read(out / "schedule.json")
        generic_probe_tune._validate(schedule, report)
        evidence._require(schedule == report["schedule"] and digest(out / "schedule.json") == report["schedule_sha256"]
                          and report["period_ps"] == schedule["period_ps"] >= report["target_ps"],
                          "changed frozen timing plan")
        if publishing:
            files["schedule.json"] = out / "schedule.json"
        delay = _bursts(top, candidate, out, "verified", final, schedule, vectors,
                        (*generic_probe_tune.ROLES, "independent"), files)
        evidence._require(delay == report.get("read_ps"), "changed probe read")
        if "frozen_sha256" in report:
            frozen = read(out / "frozen.json")
            evidence._require(digest(out / "frozen.json") == report["frozen_sha256"]
                              and frozen["training_samples_sha256"] == final["training"]["samples_sha256"]
                              and all(frozen[k] == report[k] for k in ("schedule_sha256", "selection_sha256",
                                      "route_sha256", "period_ps", "read_ps", "target_ps")),
                              "changed pre-verification read")
            if publishing:
                files["frozen.json"] = out / "frozen.json"
    checked = list(report["calibration"].values()) + list(final.values())
    evidence._require(len({b["samples_sha256"] for b in checked}) == len(checked)
                      and report["launches"] == sum(b["launches"] for b in final.values())
                      and report["passed"] == (final.keys() == vectors.keys() and all(b["passed"] for b in final.values()))
                      and report["meets_target"] == (report["passed"] and report["period_ps"] <= report["target_ps"]),
                      "inconsistent probe verdict")
    result = {key: report.get(key) for key in ("target_ps", "period_ps", "read_ps", "launches", "passed",
                                                 "meets_target", "fresh_occupied_pj", "independent_seed", "error")}
    result.update(probe_words=selection["words"]["probe"], independent_words=selection["words"]["independent"],
                  selection_sha256=report["selection_sha256"],
                  area_um2=route["cell_area_um2"], core_area_um2=route["core_area_um2"],
                  projected_min_period_ps=report.get("projected_min_period_ps"))
    if report["passed"]:
        result["min_d_ps"] = min(stage["min_d_margin_ps"] for burst in final.values()
                                 for stage in burst["stages"])
        result["min_read_ps"] = min(burst["min_margin_ps"] for burst in final.values())
    if top == "dot4" and report["passed"]:
        directory = out / "comparison" if publishing else out
        comparison = directory / ("summary.json" if publishing else "comparison.json")
        tested = read(comparison)
        baseline, rows = generic_bench.p30()
        evidence._trial(candidate, top, directory, tested, rows, fixed=True, measurements=files, probe=report)
        result["comparison"] = evidence._comparison(candidate, report, tested, rows, baseline)
        known = {word for words in rows.values() for word, _ in words}
        result["comparison"]["shared_words"] = {
            role: sorted(word for word, _ in words if word in known) for role, words in vectors.items()}
        evidence._require(tested["launches"] == 68 and tested["frozen_sha256"] == report["frozen_sha256"],
                          "missing or changed fixed-read comparison")
        if publishing:
            files["comparison.json"] = comparison
    return result


def _source(folder, top):
    """Prefer the first routed repair when present, irrespective of its timing result."""
    original = evidence._read(folder / f"{top}.json")
    repair = folder / "repair" / f"{top}.json"
    if repair.is_file():
        repaired = evidence._read(repair)
        if "routed" in repaired:
            return "repair", repair.with_suffix(".tar.xz"), repaired["routed"]["candidate"]
    row = original["routed"][0]
    return "official", folder / original["archives"][row["candidate"]]["archive"], row["candidate"]


def publish(build, folder, tops):
    """Save the measurements separately from the original route and its repair."""
    bench = evidence._read(build / "bench.json")
    dest = folder / "probe"
    dest.mkdir(exist_ok=True)
    for top in tops:
        row = bench["kernels"][top]
        source, route, name = _source(folder, top)
        candidate = Path(row["candidate"])
        out = build / top
        evidence._require(source == row["source"] and name == candidate.name and row["rank"] == 1
                          and row["summary_sha256"] == evidence.digest(out / "summary.json"),
                          f"{top}: changed probe selection")
        files = {}
        result = _audit(top, candidate, out, files)
        evidence._require(all(row[k] == v for k, v in result.items() if k in row and k != "comparison")
                          and row["status"] == ("qualified" if result["passed"] else "fail")
                          and result["target_ps"] == bench["target_ps"], f"{top}: changed probe summary")
        if "comparison" in result:
            original = row["comparison"]
            actual = result["comparison"]
            evidence._require(all(actual[k] == original[k] for k in
                                  ("passed", "roles", "launches", "error", "within_target", "energy", "shared_words")),
                              "changed P30 probe comparison")
        archive = dest / f"{top}.tar.xz"
        evidence._pack(files, archive)
        result.update(source=source, route_sha256=evidence.digest(route), candidate=name,
                      archive_sha256=evidence.digest(archive), top=top, summary_sha256=row["summary_sha256"],
                      sources_sha256=bench["sources_sha256"], physical_sha256=row["physical_sha256"])
        result["manifest_sha256"] = evidence._hash(result)
        with (dest / f"{top}.json").open("x") as stream:
            json.dump(result, stream, indent=2, allow_nan=False)
            stream.write("\n")
        check(folder, top)


def check(folder, top):
    path = folder / "probe" / f"{top}.json"
    saved = evidence._read(path)
    source, route, name = _source(folder, top)
    archive = path.with_suffix(".tar.xz")
    evidence._require(saved["manifest_sha256"] == evidence._hash({k: v for k, v in saved.items()
                                                                  if k != "manifest_sha256"})
                      and saved["source"] == source and saved["candidate"] == name and saved["top"] == top
                      and saved["route_sha256"] == evidence.digest(route)
                      and saved["archive_sha256"] == evidence.digest(archive),
                      f"{top}: changed probe archive")
    with qualification._unpack(route) as candidate, qualification._unpack(archive) as out:
        result = _audit(top, candidate, out)
        evidence._require(all(saved[k] == v for k, v in result.items())
                          and saved["summary_sha256"] == evidence.digest(out / "summary.json"),
                          f"{top}: inconsistent probe results")
    return saved
