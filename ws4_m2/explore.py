"""Compare alternatives to registered compressor cuts in the four-dot M2 shell."""
import argparse
from pathlib import Path
import json
import os

from ws4_m2 import build, build_array, fast, restructured
from ws4_m2.balance import balance, insert
from ws4.build import LIB
from surfing.single_rail import map as mapper


def compact(pulses=False):
    d = fast.compressor()
    alias = {}
    keep = []
    for c in d["cells"]:
        pins = c["pins"]
        if c["type"] == "dfxtp_1":
            if pulses:
                stage = int(c["name"].split("_")[-1]) >= 47
                c.update(type=mapper.RELAY, stage=-2 + int(stage), pins={"D": pins["D"], "X": pins["Q"]})
            else:
                alias[pins["Q"]] = pins["D"]
                continue
        keep.append(c)
    for c in keep:
        for pin, net in c["pins"].items():
            while net in alias:
                net = alias[net]
            c["pins"][pin] = net
    return dict(cells=keep, outputs=d["outputs"])


def tree():
    d = restructured.graph()
    d["tree"] = True
    cut = restructured.cut()
    if len(cut) != 16 or len(set(cut)) != 16:
        raise ValueError("Expected 16 distinct nets at the tree cut")
    for i, net in enumerate(cut):
        q = f"split_{i}"
        for c in d["cells"]:
            out = mapper.output_pin(c["type"])
            for pin in c["pins"]:
                if pin != out and c["pins"][pin] == net:
                    c["pins"][pin] = q
        d["outputs"] = [q if wire == net else wire for wire in d["outputs"]]
        d["cells"].append(dict(name=f"l0_tree_{i}", stage=0, type=mapper.RELAY, pins={"D": net, "X": q}))
    for i, net in enumerate(d["outputs"]):
        d["outputs"][i] = f"dot{i}"
        d["cells"].append(dict(name=f"l1_{i}", stage=1, type=mapper.RELAY,
                               pins={"D": net, "X": d["outputs"][i]}))
    return d


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("out", type=Path)
    p.add_argument("variant", choices=["compact", "balanced", "pulse", "tree"])
    p.add_argument("--s0", type=int, default=26, help="shared replica stages to E0")
    p.add_argument("--s1", type=int, default=12, help="additional replica stages to E1")
    p.add_argument("--taps", type=int, nargs=2, default=(6, 10), help="local replica stages per pulse bank")
    p.add_argument("--trim-shell", action="store_true", help="remove four delay buffers from the pulse shell clock")
    p.add_argument("--dot-only", action="store_true")
    p.add_argument("--cluster", action="store_true")
    p.add_argument("--profile", type=Path, help="pins.json from ws4_m2.profile")
    p.add_argument("--early", type=int, default=2100, help="E0 minimum arrival target in ps")
    p.add_argument("--late", type=int, default=2870, help="E0 latest arrival budget in ps")
    args = p.parse_args()
    root = args.out.resolve()
    lib = Path(os.environ["SKY130HD"]) / LIB
    if args.trim_shell and args.variant != "pulse":
        p.error("--trim-shell requires the pulse variant")
    if any(n % 2 or n < 2 or n > 16 for n in args.taps):
        p.error("each tap must have an even length from 2 through 16")
    if args.s0 not in range(2, 49, 2) or args.s1 not in range(4, 40, 2):
        p.error("invalid replica lengths")
    if args.variant == "balanced" and not args.profile:
        p.error("balanced requires --profile from the routed compact case")
    if args.profile and args.variant not in ("balanced", "tree"):
        p.error("only balanced and tree accept a pin profile")
    root.mkdir(parents=True)
    config = dict(tag_depth=5, macs_per_cycle=16, capture_cycles=5, compressor_ffs=0, variant=args.variant)
    if args.variant == "pulse":
        config["taps"] = args.taps
    if args.trim_shell:
        config["trim_shell"] = True
    (root / "fast.json").write_text(json.dumps(config) + "\n")
    d = tree() if args.variant == "tree" else compact(args.variant == "pulse")
    plan = {}
    if args.variant == "pulse":
        d["taps"] = [build.DEFAULT_S0[:n-1] + ("nand2_1",) for n in args.taps]
        bank = [c for c in d["cells"] if c.get("stage") == -1]
        # On the unpadded layout these paths reach the second front bank
        # first. Retain the incoming pulse's hold window on the next launch.
        pads = {i: 1 for i in (1, 2, 4, 5, 6, 7, 8, 9, 10, 12, 13, 17, 19, 20, 21)}
        pads[0] = 2
        plan = {bank[i]["name"] + "/D": n for i, n in pads.items()}
    elif args.profile:
        data = json.loads(args.profile.read_text())
        plan = balance(d, data, args.early, args.late)
        if args.variant == "tree":
            for i in range(10):
                data[f"l1_{i}/D"] = data[f"slot0_b{i}/D"]
            plan.update(balance(d, data, 4540, 5450, stage=1))
    if plan:
        print("Additional delay cells", sum(plan.values()))
        (root / "padding.json").write_text(json.dumps(plan, indent=2) + "\n")
        insert(d, plan)
    build.build_dot(root / "dot", lib, design=d)
    if args.dot_only:
        return
    s0 = (build.DEFAULT_S0 * 3)[:args.s0-1] + ("nand2_1",)
    s1 = (build.DEFAULT_S1 * 2)[:args.s1-3] + ("nand2_1",)*3
    build.build_gen(root / "gen", lib, s0, s1, pointer=("inv_2", "inv_2"), fast=True)
    build_array.build_array(root / "array4", root / "gen", root / "dot", 4, 1.25, fast=True, trim_shell=args.trim_shell)
    if args.cluster:
        build.build_cluster(root / "cluster4", root / "gen", root / "dot", lib)


if __name__ == "__main__":
    main()
