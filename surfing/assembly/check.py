"""Compare all extracted transistors with the named generated-cell netlist."""

from pathlib import Path
import json
import sys

from geometry import ROOT, ROUTE, read, ownership, TOP, HD, FAMILY
sys.path.insert(0,str(ROOT))
from surfing.layout.compare import read as spice_read, flatten, match as match_cell
from surfing.macro.extract import match


def devices(deck):
    return {name:(pins,params,[(tok,opts) for tok,opts in body if tok[0].startswith("x")])
            for name,(pins,params,body) in deck.items()}


def folded_equivalence():
    """Check folded physical fingers against the common reference used for node names."""
    tight,folded = (devices(spice_read((ROOT/"surfing"/path).read_text()))
                    for path in ("autocell/tight.spice","cell_shrink/folded.spice"))
    if tight.keys()!=folded.keys():
        raise ValueError("Tight and folded cell lists differ")
    for name,(pins,_,_) in tight.items():
        if folded[name][0]!=pins:
            raise ValueError(f"Folded port order differs for {name}")
        match_cell(list(flatten(tight,name)),list(flatten(folded,name)),
                   {k:k for k in (*pins,"0")})


def design_bindings(source, parts, ports, nets):
    """Bind every DEF instance and terminal to the selected physical schematic."""
    if source["physical_kinds"]!={name:p[0] for name,p in parts.items()}:
        raise ValueError("Physical masters differ between graph.json and DEF")
    if source["ports"].keys()!=ports.keys() or source["nets"].keys()|{"VDD","VSS"}!=nets.keys():
        raise ValueError("Top ports or named nets differ from graph.json")
    design = {("PIN",name):name for name in ports}
    for name,(_,pins) in source["cells"].items():
        for pin,net in pins.items():
            design[name,pin] = net
        hd = parts[name][0].startswith(HD)
        design[name,"VPWR" if hd else "vdd"] = "VDD"
        design[name,"VGND" if hd else "vss"] = "VSS"
    if design!=ownership(parts,nets):
        raise ValueError("Terminal wiring differs between graph.json and DEF")
    return design


def compare(text):
    parts,ports,nets,_ = read()
    owners = design_bindings(json.loads((ROUTE/"graph.json").read_text()),parts,ports,nets)
    if FAMILY=="folded":
        folded_equivalence()
    logic = f"relay_trim/{FAMILY}.spice" if FAMILY in ("trimmed","relay_and") else "autocell/tight.spice"
    if FAMILY in ("weak","stagger"):
        logic = "boost_power/weak.spice" if FAMILY=="weak" else "exit_access/stagger.spice"
    library = devices(spice_read("\n".join((ROOT/"surfing"/key).read_text()
                                          for key in (logic,"autocell/narrow.spice"))))
    if any(master.startswith(HD) for master,*_ in parts.values()):
        from hd import schematics
        library.update(devices(spice_read(schematics())))
    reference = []
    for instance,(master,*_) in sorted(parts.items()):
        if master.startswith("pad"):
            continue
        if master.startswith(HD):
            supply = {"vgnd":"0","vnb":"0","vpb":"vdd","vpwr":"vdd"}
            portnames = [supply[p] if p in supply else owners[instance,p.upper()].lower()
                         for p in library[master][0]]
        else:
            portnames = [owners[instance,p].lower() for p in library[master][0]]
        reference.extend(flatten(library,master,prefix=instance+"_",bindings=portnames))
    actual = list(flatten(devices(spice_read(text)),TOP))
    if len(actual)!=len(reference):
        raise ValueError(f"Expected {len(reference)} MOS, got {len(actual)}")
    signals = {net.lower() for net in nets}
    names = match(reference,actual,signals)
    report = {"drawn_fets":len(actual),"named_nets":len(signals),"internal_nets":len(names)-len(signals)}
    return report,names,list(ports)


def graph(text):
    return compare(text)[0]


if __name__ == "__main__":
    print(graph(Path(sys.argv[1]).read_text()))
