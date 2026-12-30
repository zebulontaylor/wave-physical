"""Sample the SKY130 1.8 V PM3 mismatch terms independently for each extracted MOS."""

from collections import Counter
from hashlib import sha256
from math import isclose, sqrt
from random import Random
import re
import subprocess

from surfing import sweep
from surfing.reference import hd
from surfing.tile import shared


def geometry(line):
    parts = line.split()
    match = re.fullmatch(r"sky130_fd_pr__([np])fet_01v8__model", parts[5])
    family = "h" if parts[5] == hd.HVT+"model" else match[1] if match else None
    fields = dict(p.split("=") for p in parts[6:])
    if (not family or fields.get("nf") != "1" or fields.keys() !=
            {"l", "w", "nf", "ad", "as", "pd", "ps", "nrd", "nrs", "sa", "sb", "sd"}):
        raise ValueError(f"expected one extracted transistor: {line}")
    return family, float(fields["l"]), float(fields["w"])


def probe(d, dest):
    """Ask ngspice to resolve model bins, including geometries on bin boundaries."""
    sweep.fetch_models()
    shared.stage(dest, d["corner"])
    nominal = (dest/"models.spice").read_text()
    if "hd.spice" in d["cell_files"]:
        nominal += "\n" + hd.hvt_models(d["corner"])
    # 'show' truncates long model names. Shorten only the probe's aliases.
    short = re.sub(r"sky130_fd_pr__([np])fet_01v8__model", r"b\1", nominal)
    (dest/"short.inc").write_text(short.replace(hd.HVT+"model", "bh"))
    sizes = sorted({geometry(line) for text in d["cell_files"].values()
                    for line in text.splitlines() if line.startswith("M")})
    rows = [d["deck"].split('.include "models.spice"')[0], '.include "short.inc"']
    rows.extend(f"M{i} 0 0 0 0 b{pol} l={l} w={w}" for i, (pol, l, w) in enumerate(sizes))
    rows += [".control", *(f"show m{i} : l w" for i in range(len(sizes))), "quit", ".endc", ".end"]
    (dest/"bins.sp").write_text("\n".join(rows)+"\n")
    log = subprocess.run(["ngspice", "-n", "-b", "bins.sp"], cwd=dest, text=True,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=True).stdout
    (dest/"bins.log").write_text(log)
    matches = re.findall(r"device\s+m(\d+)\s+model\s+b([nph])\.(\d+)\s+l\s+(\S+)\s+w\s+(\S+)", log)
    if len(matches) != len(sizes) or re.search(r"warning|error", log, re.I):
        raise ValueError(f"check {dest/'bins.log'}")
    table = {}
    for i, pol, index, length, width in matches:
        size = sizes[int(i)]
        if size in table or size[0] != pol or not all(
                isclose(float(v), x*1e-6) for v,x in zip((length, width), size[1:])):
            raise ValueError("ambiguous geometry readback")
        table[size] = card(pol, index, d["corner"])
    return table


def card(pol, index, corner):
    """Retain the original bin equations and independently compute readback targets."""
    prefix = hd.HVT if pol == "h" else f"sky130_fd_pr__{pol}fet_01v8__"
    cache = hd.CACHE if pol == "h" else shared.CACHE
    source = (cache/f"{prefix}{corner}.pm3.spice").read_text()
    mismatch = (cache/f"{prefix}mismatch.corner.spice").read_text()
    params = dict(re.findall(r"^\.param (\w+)=[ \t]*(\S+)", mismatch, re.M))
    body = source.split(f".model {prefix}model.{index} ", 1)[1].split(".model ")[0].split(".ends ")[0]
    # Collapse comments and continuations so the per-device cards fit in memory.
    body = " ".join(line.removeprefix("+ ").strip() for line in body.splitlines()
                    if line and not line.startswith("*")).replace(" = ", "=")
    keys = ("vth0", "toxe", "voff") + (("nfactor",) if pol in ("p", "h") else ())
    terms = {}
    for key in keys:
        name = f"{prefix}{key}_slope"
        match = re.search(rf"\b{key}=\{{([^}}]+?)\+{name}_spectre\*\((.*?)({name}\d*)/sqrt\(l\*w\*mult\)", body)
        if not match or f"vary {name}_spectre dist=gauss std = 1.0" not in source:
            raise ValueError(f"unexpected mismatch expression for {name}")
        base, factor, coefficient = match.groups()
        if key == "toxe":
            if not factor.endswith("*(") or not isclose(float(factor.split("*")[0]), float(base)):
                raise ValueError("expected relative oxide thickness mismatch")
        elif factor:
            raise ValueError(f"unexpected multiplier for {key}")
        terms[key] = (float(base), float(params[coefficient]) * (float(base) if factor else 1))
        body = body.replace(name+"_spectre", "%("+key+")s")
    if "_spectre" in body or body.count("sqrt(l*w*mult)") != len(keys):
        raise ValueError("unhandled mismatch term")
    return f"{pol}.{index}", body, terms


def draws(seed, path, terms):
    """Preserve device draws when changing the period or cutting the fan-in."""
    return {key: Random(f"{seed}/{path}/{key}").gauss(0, 1) if seed else 0.0
            for key in terms}


def vary(d, table, seed, *, threshold_mv=None):
    """Clone each model. Instance offsets in mV add to NMOS Vth0 and subtract from PMOS Vth0."""
    masters = {}
    for text in d["cell_files"].values():
        for name, body in re.findall(r"^\.subckt (\w+) (.*?)^\.ends", text, re.M | re.S):
            if name in masters or any(line.startswith("X") for line in body.splitlines()):
                raise ValueError(f"expected a unique flat master: {name}")
            masters[name] = body
    output, cards, cells, checks = [], [], [], []
    counts, expected, seen = Counter(), {}, set()
    instances = set()
    for line in d["deck"].splitlines():
        if not line.startswith("X"):
            if line not in {f'.include "{name}"' for name in d["cell_files"]}:
                output.append(line)
            continue
        call, master = line.rsplit(" ", 1)
        inst = call.split()[0].lower()
        instances.add(inst)
        output.append(f"{call} local_{inst}")
        lines = masters[master].splitlines()
        cells.append(f".subckt local_{inst} {lines[0]}")
        for device in lines[1:]:
            if not device.startswith("M"):
                cells.append(device)
                continue
            path = inst+"."+device.split()[0].lower()
            if path in seen:
                raise ValueError(f"duplicate MOS {path}")
            seen.add(path)
            shape = geometry(device)
            _, length, width = shape
            label, body, terms = table[shape]
            counts[label] += 1
            unique = f"oc{len(seen)}"
            sigma = draws(seed, path, terms)
            body = body.replace("sqrt(l*w*mult)", f"sqrt({length}*{width}*1)")
            if threshold_mv is not None:
                if inst not in threshold_mv or body.count(" vth0={") != 1:
                    raise ValueError(f"missing threshold assignment or Vth0 expression at {path}")
                offset = threshold_mv[inst] * (1e-3 if shape[0] == "n" else -1e-3)
                body = body.replace(" vth0={", " vth0={" + str(offset) + "+")
            cards.append(f".model {unique} " + body % sigma)
            cells.append(device.replace(device.split()[5], unique))
            for key, (base, slope) in terms.items():
                if threshold_mv is not None and key == "vth0":
                    base += offset
                expected[f"@{unique}[{key}]"] = base + sigma[key]*slope/sqrt(length*width)
            checks.append("print " + " ".join(f"@{unique}[{key}]" for key in terms) + " >> readback.txt")
        cells.append(".ends")
    if not seen:
        raise ValueError("empty device population")
    if threshold_mv is not None and instances != threshold_mv.keys():
        raise ValueError("unexpected instances in threshold assignment")
    text = "\n".join(output)+"\n"
    text = text.replace('Vdd vdd 0', '.include "local.spice"\nVdd vdd 0')
    text = text.replace(".control\n", ".control\nset numdgt=14\n"+"\n".join(checks)+"\n")
    ann = dict(d["annotation"], mismatch_seed=seed, devices=len(seen), bins=dict(sorted(counts.items())),
               nominal_deck_sha256=sha256(d["deck"].encode()).hexdigest())
    local = "\n".join([*reversed(cards), *cells, ""])
    if "hd.spice" in d["cell_files"]:
        # The HVT parameter definitions normally precede the HD subcircuits.
        local = hd.hvt_models(d["corner"]).split(".model ", 1)[0] + local
    return dict(d, deck=text, annotation=ann, cell_files={"local.spice":local}), expected


def verify(log, expected):
    matches = re.findall(r"^(@oc\d+\[\w+\]) = (\S+)", log, re.M)
    if len(matches) != len(expected) or dict(matches).keys() != expected.keys():
        raise ValueError("missing or repeated BSIM4 parameter readback")
    for key, value in matches:
        if not isclose(float(value), expected[key], rel_tol=1e-10, abs_tol=1e-18):
            raise ValueError(f"wrong BSIM4 readback: {key} = {value}, expected {expected[key]}")
    return dict(parameters=len(expected), sha256=sha256(log.encode()).hexdigest())
