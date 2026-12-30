"""Local replica taps and distributed choppers for the compressor cuts."""
from ws4_pvt.build_macro import _inv_stage
from surfing.single_rail.map import PREFIX


def emit(design, lines, comb, decl, declared, comb_decl):
    taps = design["taps"]
    prev = "clk"
    for k, stages in enumerate(taps):
        bank = [c for c in design["cells"] if c.get("stage") == k - 2]
        if len(bank) != (47, 22)[k] or len(stages) % 2:
            raise ValueError("Unexpected front bank or inverting replica")
        for j, cell in enumerate(stages):
            n = f"tap{k}_{j}"
            lines.append(f"  wire {n};")
            lines.append(_inv_stage(n+"_d", cell, prev, n, "rep_hi", "rep_lo"))
            prev = n
        tag = f"f{k}"
        wave = tag+"_wave"
        lines += [f"  wire {tag}_n, {wave};",
                  f"  {PREFIX}inv_2 {tag}_a (.A({prev}), .Y({tag}_n));",
                  f"  {PREFIX}inv_8 {tag}_b (.A({tag}_n), .Y({wave}));"]
        # Split the pulse fanout across copies of the local E0 chopper.
        for start in range(0, len(bank), 15):
            n = f"fc{k}_{start // 15}"
            lines += [f"  wire {n}_0, {n}_1, {n}_2, {n}_n;",
                      _inv_stage(n+"_d0", "xnor2_1", wave, n+"_0", "rep_hi", "rep_lo"),
                      _inv_stage(n+"_d1", "a22oi_1", n+"_0", n+"_1", "rep_hi", "rep_lo"),
                      _inv_stage(n+"_d2", "o22ai_1", n+"_1", n+"_2", "rep_hi", "rep_lo"),
                      f"  {PREFIX}nand2_4 {n}_g (.A({wave}), .B({n}_2), .Y({n}_n));"]
            group = bank[start:start+15]
            for j in range((len(group)+4)//5):
                lines += [f"  wire {n}_e{j};",
                          f"  {PREFIX}clkinv_4 {n}_drv{j} (.A({n}_n), .Y({n}_e{j}));"]
            for i, cell in enumerate(group):
                d, q = (cell["pins"][p] for p in ("D", "X"))
                decl(q, lines, declared)
                decl(q, comb, comb_decl)
                lines.append(f"  {PREFIX}dlxtp_1 front{k}_{start+i} (.D({d}), .GATE({n}_e{i//5}), .Q({q}));")
                comb.append(f"  assign {q} = {d};")
