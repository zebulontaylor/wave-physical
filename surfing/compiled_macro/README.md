# Put a compiled pulse block inside a parent design

Build a block LEF and a packed Verilog adapter from a [registered route](../compile_io/ROUTING.md).
The optional RV32 build maps the [retimed processor](../../../wave-rv32/surfing/README.md#retimed-operand-reads)
with one instance of that block. The processor and the block have separate timing checks.
**There is no verified processor clock or routed parent.** The archived block itself
[misses 11 of 128 bits at TT 760 ps](../../../wave-rv32/surfing/physical/README.md#what-changed-after-routing).

## Reproduce the RV32 handoff

From `wave-physical`, use Python 3.10+, Yosys with ABC, OpenSTA and the
[SKY130HD directory](../../route/README.md). Use a fresh output directory.
The commands below read the archived route without invoking OpenROAD.

```sh
work=$(mktemp -d)
tar xJf surfing/compile_io/evidence/routes/rv32_exec.tar.xz -C "$work"
graph=../wave-rv32/surfing/exec/graph.json
python3 -B -m surfing.compiled_macro "$graph" "$work/rv32_exec" "$work/parent" --rv32
cmp surfing/compiled_macro/rv32.json "$work/parent/summary.json"
(cd "$work/parent" && sta -threads 1 -no_init -exit link.tcl)
python3 -B -m unittest discover -s surfing/compiled_macro
```

OpenSTA prints `Linked 65 inputs and 32 outputs on u_exec`. This checks linkage
only. The [rebuild test](test_macro.py) uses the same inputs when Yosys
and `SKY130HD` are available. The other tests need neither.

For another registered circuit, supply its lowered JSON and completed route
and omit `--rv32`. For example, after [routing Add8](../compile_io/PLACEMENT.md#route-and-replay),
run the following command from the same directory.

```sh
python3 -B -m surfing.compiled_macro ../wave-eda/build/surf_lower/add8_wave.json \
    build/surfing/compile_io/add8_wave "$work/add8"
```

[The exporter](abstract.py) checks the route records, rebuilds the physical graph
and devices, compares every DEF terminal and rechecks the SPEF. It writes
`macro.lef`, a `macro.v` black box, `adapter.v`, three Liberty files and
`interface.json` with each port's geometry and load. `summary.json` includes
the input and output hashes. The adapter connects `tx[i]` to `exti` and
`out[i]` to `captured[i]` in the graph's launch and capture order.
Replicated transmitter pairs still share one external bit.

## Processor binding

`--rv32` [proves both settled rails](../../../wave-eda/surfing/lower/prove.py)
against [the registered ADD/SUB specification](../../../wave-rv32/surfing/exec/operation.sv)
before synthesis. [The binding](rv32_bind.sv) presents `{sub, b, a}` or
a zero word on a bubble. All clocks continue. The input latches and output
flops reside in the block. Only validity shifts through `LATENCY + 1` bits
beside the controller's ordinary tags. The default assumes capture at
edge `n + 1`. `--latency 3` selects a three-cycle controller without changing
the macro or adding data registers. Neither setting programs a hardware delay.
Controller reset discards pending words. The independent active-high
`macro_clear` initializes the analog receivers before launch. Its release
must be checked against the first pulse.

The [one-cycle map](rv32.json) has 1,675 controller flops. The
[earlier timing proxy](../../../wave-rv32/timing/retimed/l1.json) had 1,772,
including 65 surrogate launch and 32 surrogate capture flops.
The controller's 90,854.6368 µm² includes 65 drive buffers and 32 isolation
buffers. Counting the occupied macro cells once adds 40,367.4656 µm² for
131,222.1024 µm² total. For floorplanning use the entire 98,887.68 µm²
macro footprint in place of its cell area. The resulting 189,742.3168 µm²
excludes controller whitespace, CTS, routing headroom and any halo.

## Parent layout and timing

[The link script](link.tcl) also contains the OpenROAD imports and logical
VDD/VSS connections for a future layout. Keep the macro unmirrored and align
its origin to multiples of 460 nm in X and 680 nm in Y on the same track grid.
The 65 south inputs and 32 north outputs use met2. Clock and clear enter on
west met3. The LEF retains routed metal in the access bands as obstructions
where it extends outside pin shapes. Check access again with the parent router.

The met4 and met5 supply pins are the DEF stripes, which stop inside this
block. The exporter checks via4 crossings and leaves 22 VDD and 24 VSS
straight met5 approaches open after checking spacing to other block metal.
`geometry.reserved_met5_nm` lists these gaps. The parent must draw the
connections and verify routing, current and voltage drop. The original
DEF also retains the [met2 hole](../assembly/README.md#rv32-execution-block-and-metal-2-hole-repair).
A separately repaired mask has different metal and still fails default Magic.

The Liberty files contain **no timing arcs**. Input capacitance adds the
extracted wire load, including coupling once, to known HD sink capacitances.
At TT the data pins present 12.652–17.433 fF and the root clock 151.603 fF.
Clear includes 69.093 fF of wire only. Its 32 custom receiver gates lack
Liberty loads. Output wires inside the macro add 1.917–2.702 fF.
Beyond each output, the TT isolation input consumes 1.727 fF of the
[standalone bench's 6 fF](../compile_io/README.md#what-the-compiler-adds).
Matching that external load would leave 4.273 fF for parent wire.
Replace the bench load with the actual routed network for electrical replay.

Measure the propagated root phase, high width and slew, earliest and latest
data relative to that root, and the captured return through bypass and memory
logic. The [controller's 6,200 ps screen](../../../wave-rv32/timing/retimed/README.md)
uses a different boundary and cannot qualify the linked design.
