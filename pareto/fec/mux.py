"""Generate polarity-specific paths for the two multiplexers used by ABC."""

import re
from gate import models


def conditions(invert):
    data = "negative_unate" if invert else "positive_unate"
    arcs = {("A0",data):"", ("A1",data):""}
    for sense in ("positive_unate","negative_unate"):
        # Output polarity on S depends on which data value is selected by S=1.
        a = int((sense == "negative_unate") != invert)
        arcs["S",sense] = f"A0 == 1'b{a} && A1 == 1'b{1-a}"
    return arcs


def generate(lib,kinds):
    muxes = {kind for kind in kinds if re.fullmatch(r"sky130_fd_sc_hd__mux2i?_\d+",kind)}
    tagged, text = models.generate(lib,kinds - muxes)
    if not muxes:
        return tagged,text

    def model(match):
        nonlocal text
        kind = match[1]
        if kind not in muxes:
            return match[0]
        muxes.remove(kind)
        invert = "__mux2i_" in kind
        pins = dict(models.PIN.findall(match[0]))
        out = "Y" if invert else "X"
        if set(pins) != {"A0","A1","S",out}:
            raise ValueError("unexpected mux pins")
        function = models._attribute(pins[out],"function")
        if function != ("(!A0&!S) | (!A1&S)" if invert else "(A0&!S) | (A1&S)"):
            raise ValueError("unexpected mux function")
        arcs = conditions(invert)
        paths = []

        def path(entry):
            arc = entry[0]
            pin = models._attribute(arc,"related_pin")
            cond = arcs.pop((pin,models._attribute(arc,"timing_sense")))
            if models._attribute(arc,"timing_type") != "combinational" or re.search(r"\b(when|sdf_cond)\s*:",arc):
                raise ValueError("unexpected mux delay condition")
            prefix = f"if ({cond}) " if cond else ""
            paths.append(f"        {prefix}({pin} => {out}) = (1, 1);")
            if cond:
                arc = arc.replace("timing () {",f'timing () {{\n                sdf_cond : "{cond}";')
            return arc

        group = models.ARC.sub(path,pins[out])
        if arcs:
            raise ValueError("missing mux timing arcs")
        text += f"""
module {kind}(input A0, A1, S, output {out});
    assign {out} = {function};
    specify
{chr(10).join(paths)}
    endspecify
endmodule
"""
        return match[0].replace(pins[out],group)
    tagged = models.CELL.sub(model,tagged)
    if muxes:
        raise ValueError("missing mux library cells")
    return tagged,text
