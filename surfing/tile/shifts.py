"""Apply deterministic threshold offsets to evaluation stacks and timing spines."""

import re


# Names below are the evaluation branches in cells/dual.spice. Keepers,
# output drivers, reset paths and the boost device retain nominal thresholds.
BRANCHES = {
    "sand": ("11", "00", "01", "10"),
    "sxor": ("01", "10", "00", "11"),
    "smaj": ("abt", "bct", "cat", "abf", "bcf", "caf"),
    "sbuf": ("tt", "ff"),
}


def devices(d, data_mv, timing_mv, split, arith_only=False):
    """Return delvto in V. Split reverses signs in the second half of each level."""
    result = {}
    ops = {n["id"]: n["op"] for n in d["graph"]["nodes"]}
    if data_mv:
        for level in d["pins"]["leaves"][1:]:
            for j, node in enumerate(level):
                i = int(node[1:])
                if arith_only and ops[i] == "sbuf":
                    continue
                sign = -1 if split and 2*j >= len(level) else 1
                for branch in BRANCHES[ops[i]]:
                    for fet in ("top", "bot"):
                        key = f"@m.xg{i}.x{branch}.x{fet}.mfet[delvto]"
                        result[key] = sign*data_mv/1000
    if timing_mv:
        spines = d["pins"]["spines"]
        for k, taps in enumerate(spines):
            sign = -1 if split and 2*k >= len(spines) else 1
            for j in range(len(taps)+2):
                for inv in (f"neg{j}", f"clk{j+1}"):
                    # A larger threshold magnitude means more negative Vtp.
                    prefix = f"@m.xb{k}_{inv}"
                    result[f"{prefix}.xn.mfet[delvto]"] = sign*timing_mv/1000
                    result[f"{prefix}.xp.mfet[delvto]"] = -sign*timing_mv/1000
    return result


def perturb(d, data_mv, timing_mv, split=False, arith_only=False):
    """Insert and read back each BSIM4 override before the transient analysis."""
    if not data_mv and not timing_mv:
        return d
    shifts = devices(d, data_mv, timing_mv, split, arith_only)
    commands = "".join(f"alter {key} = {v}\nprint {key}\n" for key, v in shifts.items())
    if d["deck"].count("\ntran ") != 1:
        raise ValueError("expected exactly one transient analysis")
    deck = d["deck"].replace("\ntran ", "\n" + commands + "tran ")
    return dict(d, deck=deck, variation=dict(data_mv=data_mv, timing_mv=timing_mv,
                                              split=split, arith_only=arith_only, count=len(shifts)))


def verify(d, log):
    if "variation" in d:
        cfg = d["variation"]
        want = devices(d, cfg["data_mv"], cfg["timing_mv"], cfg["split"], cfg["arith_only"])
        lines = re.findall(r"(@\S+\[delvto\])\s*=\s*(\S+)", log)
        observed = {k:float(v) for k, v in lines}
        if observed != want or len(lines) != cfg["count"]:
            raise ValueError(f"incorrect device offsets, verified {len(lines)} of {len(want)}")
