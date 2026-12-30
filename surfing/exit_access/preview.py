"""Create a placement-only copy with alternate generated arithmetic masks."""

from argparse import ArgumentParser
import json
from pathlib import Path
import shutil

from surfing.assembly.compiled import check_source, digest
from surfing.wires.build import macro_text
from surfing.grouping.group import _geometry


HERE = Path(__file__).resolve().parent


def write(path, data):
    path.write_text(json.dumps(data,sort_keys=True,indent=2)+"\n")


def project(source,dest):
    """Preserve the original DEF and all control shapes. Discard all signal wires."""
    graph = json.loads((source/"graph.json").read_text())
    if graph.get("profile")!="folded" or graph.get("topology")!="compiled":
        raise ValueError("Use a generated folded-core layout")
    check_source(source,graph)
    inputs = json.loads((source/"inputs.json").read_text())
    original = {name:digest(source/name) for name in ("graph.json","cells.lef","source.spice","placed.def")}
    for name,key in original.items():
        if name!="placed.def" and key!=inputs[name]:
            raise ValueError(f"Modified route input {name}")
    views = HERE/"stagger.lef"
    text = (source/"cells.lef").read_text()
    alternate = views.read_text()
    for kind,shape in _geometry(alternate).items():
        if kind not in graph["counts"]:
            continue
        w,h,pins = _geometry(text)[kind]
        if shape[:2]!=(w,h) or shape[2].keys()!=pins.keys():
            raise ValueError(f"{kind} is incompatible with the original placement")
        text = text.replace(macro_text(text,kind),macro_text(alternate,kind))
    graph.update(profile="stagger",layout_sha256=digest(views),
                 alternate_sha256=digest(views),dense_spice_sha256=digest(HERE/"stagger.spice"))
    dest.mkdir(parents=True,exist_ok=False)
    for name in ("placed.def","source.spice"):
        shutil.copyfile(source/name,dest/name)
    write(dest/"graph.json",graph)
    (dest/"cells.lef").write_text(text)
    projected = {name:digest(dest/name) for name in original}
    write(dest/"inputs.json",{"sky130hd.tlef":inputs["sky130hd.tlef"],**projected})
    check_source(dest,graph)
    write(dest/"projection.json",dict(scope="placement_only",original=original,projected=projected))


if __name__=="__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("source",type=Path)
    parser.add_argument("dest",type=Path)
    args = parser.parse_args()
    project(args.source,args.dest)
