# Route a SKY130 design

Run these commands from the `wave-physical` root with Yosys, OpenSTA (`sta`)
and a built OpenROAD checkout. Use the checkout's `test/sky130hd` directory
for both mapping and routing. It contains the LEFs, Liberty files, power grid,
routing settings and extraction rules used here. The launcher uses `flock`
on `build/route.lock` to run one OpenROAD job at a time in this checkout.

```sh
export OPENROAD_ROOT=/path/to/OpenROAD
export OPENROAD="$OPENROAD_ROOT/build/bin/openroad"
export SKY130HD="$OPENROAD_ROOT/test/sky130hd"
```

If the OpenROAD binary requires `libyaml-cpp.so.0.7`, include a matching
build in `LD_LIBRARY_PATH` for the commands below.

## Run an isolated comparison

Use a fresh name for each layout. These commands route the retimed dot
product and its carry-save alternative into `build/trials/example/`, then
compare the two at the same launch rate. They leave `build/route/` intact.

```sh
python3 scripts/trial.py --name example --top dot4cut_pipe \
  --rtl ../wave-array/rtl/dot4cut.sv --bits 32 10 22
python3 scripts/trial.py --name example --top dot4csa_wave \
  --rtl ../wave-array/rtl/dot4csa.sv --bits 32 10 0 \
  --plan ../wave-lab/reports/arithmetic/plans/csa2.json
python3 ../wave-lab/scripts/compare.py --routed --build build/trials/example \
  --design dot4csa --baseline-design dot4cut
```

`--bits` gives the expected launch, capture and midpoint register counts.
Use zero midpoint registers for a wave top. The built-in `dot4`, `sll` and
`parity` designs already define these counts and their RTL paths. For
multiple files, pass supporting modules to `--extra-rtl`. For example,
the 2×2 carry-save tile uses a 260 µm core and two source files.

```sh
python3 scripts/trial.py --name tile --top tiledcsa_wave --bits 64 40 0 \
  --rtl ../wave-array/rtl/tiledcsa.sv --extra-rtl ../wave-array/rtl/dot4csa.sv \
  --core-um 260
```

Without `--plan`, the trial routes the original mapped design. Use that
result as input to the [balancer](../../wave-eda/balance/README.md).
A plan identifies the top and SHA-256 of the original `mapped.v`. Each
edit either inserts a chain at a specific load pin or changes drive
strength within one cell family. For example, the following edit adds
six noninverting cells to the `sum[0]` data pin of the original dot product.

```json
{
  "top": "dot4_wave",
  "mapped_sha256": "db757cb15633636b1dd5f6f91b359db2186a9164fe7d2140056181142c67f10c",
  "edits": [
    {"sink": "_552_/D", "cell": "sky130_fd_sc_hd__dlygate4sd3_1", "count": 6}
  ]
}
```

Save the plan as `probe.json` and run it in a fresh directory.

```sh
python3 scripts/trial.py --name branch_example --top dot4_wave --plan probe.json
```

Inspect `_552_/D:fall` in `build/trials/branch_example/route/dot4_wave/timing.json`.
At TT its early arrival moved from 580 ps in the
[original](../../wave-lab/reports/sky130/dot4_wave.json) to 3819 ps. The
3239 ps change includes rerouting and clock skew. Other short paths still
limit the design.

The driver maps once, edits the Yosys JSON, writes the new Verilog and
repeats physical design and extraction. If the hash differs, regenerate
the plan against the new mapping. The [equivalence checks](../equiv/README.md)
audit the exact load changes and prove register-input and output equivalence
before and after routing.

Inspect `build/trials/<name>/route/<top>/trial.json` for the area before
fillers, delay cells, clock counts, tool versions, hashes and period limits.
The hashes identify exact inputs for one trial. OpenRCX writes a timestamp
in the SPEF `*DATE` header, so repeated extractions can have different hashes
even when the parasitics match.
The driver rejects incomplete annotation, missing pulse checks and routed
electrical violations. Empty period windows remain useful measurements.
`windows.all` intersects the corners at one period and zero phase.
For a wave trial, `--wave-cycles K` sets the output capture edge used to
compute these windows. The default is two. Other values are recorded in
`trial.json` as `wave_cycles`. A launch every cycle leaves `K` periods for
setup and requires at least `K - 1` periods of hold against the next launch.
The flag changes the timing analysis only. For registered alternatives,
the [pipeline route](../pareto/route/README.md) checks each stage in one
cycle and records total latency separately in `pipeline_cycles`.

For each corner, the lower bound is the larger of the data timing bound and
the clock pulse floor. With a 50% duty clock, changing the period by 2 ps
changes each half-cycle by 1 ps. At the 10,000 ps reference period, a pin
with width slack `S` and uncertainty `U` requires at least
`ceil(10000 + 2 × (U − S))` ps. Both polarities of every flop clock pin
contribute. This check covers register clock widths. Use the
[timed bench](../gate/README.md) for data transitions.

## Reuse a routed trial

Pass the completed build to `--seed-trial` and use a fresh trial name.
The replacement plan lists every desired edit against the original
`mapped.v`. For example, this changes the `example` dot product from
`csa2` to `csa5`.

```sh
python3 scripts/trial.py --name csa5_retry --top dot4csa_wave \
  --rtl ../wave-array/rtl/dot4csa.sv --bits 32 10 0 \
  --seed-trial build/trials/example \
  --plan ../wave-lab/reports/arithmetic/plans/csa5.json
```

Keep the same RTL, libraries, original mapping, core size and clock
settings. The driver checks the seed's hashes and compares the loaded
database with its routed netlist and DEF. OpenROAD keeps the floorplan,
pins and clock tree. It adds or removes delay stages, changes drive
strengths and reconnects changed loads. Legalization can move nearby
cells. Incremental global routing updates affected nets, then detailed
routing checks the full design using the surviving wires.

Every trial extracts fresh parasitics, checks the route and repeats timing
and equivalence. In `trial.json`, `reuse.retained_cells` counts instances
with the same name, master, location and orientation as in the seed.
`reuse.retained_routes` counts nets with the same name and identical
routed DEF geometry. Compare these counts with `prior_cells` and
`prior_routes`. The counts exclude fillers, taps and special nets.

## Replicate a mapped kernel

To keep the same logic in each dot product, route one unedited kernel and
pass its mapped directory to `--tile-map`. For example, the compact kernel
uses explicit SKY130 cells selected by `SKY130_COMPACT` during mapping.

```sh
python3 scripts/trial.py --name kernel --top dot4compact_wave \
  --rtl ../wave-array/rtl/dot4compact.sv --bits 32 10 0
python3 scripts/trial.py --name compact_tile --top tiledcompact_wave \
  --rtl ../wave-array/rtl/tiledcompact.sv --extra-rtl ../wave-array/rtl/dot4compact.sv \
  --bits 64 40 0 --core-um 260 --tile-map build/trials/kernel/dot4compact_wave
```

The mapper verifies the kernel's RTL, library and netlist hashes against
the adjacent routed trial. Four copies share 64 input registers and drive
40 output registers. The [RTL proof](../equiv/README.md#compare-a-new-mapping-with-the-rtl)
and template hashes go in `tile_map.json`. To reproduce the
[calibrated tile](../../wave-lab/reports/calibration/README.md), repeat
the tile command with a fresh name and add
`--plan ../wave-lab/reports/calibration/plans/tile_cm3100.json`.
For the carry-save implementation, use the same mapping procedure with
`dot4csa_wave` and `tiledcsa_wave` and a plan bound to that tile's `mapped.v`.

For a registered comparison, repeat the compact tile command with a fresh
name and `--top tiledcompact_pipe --bits 64 40 60`. This [cut](../scripts/compact_cut.py)
registers 15 bits per dot product, including the four low result bits.
The second stage finishes columns 4 through 8 and returns the final carry
as bit 9. To move the cut, set the third `--bits` value to 48, 52, 56, 60,
76 or 88 for 12, 13, 14, 15, 19 or 22 bits per dot respectively.

For example, if you named the repaired tile `tile_cm3100` and the registered
variant `compact_cut15`, run the following comparison. It reports per-corner
period limits for both designs and a common-period intersection.

```sh
python3 ../wave-lab/scripts/compare.py --routed --design tiledcompact \
  --build build/trials/tile_cm3100 --baseline-design tiledcompact \
  --baseline-build build/trials/compact_cut15
```

To transfer a delay-only kernel plan to the four copies, use
`scripts/tile_map.py`. This example produces the archived `tile_cm2700`
plan from the unedited tile above. The optional `--launch-drive 2`
selects `dfxtp_2` for shared launch registers.

```sh
python3 scripts/tile_map.py --build build/trials/compact_tile \
  --plan ../wave-lab/reports/calibration/plans/compact_mix1.json \
  --launch-drive 2 --out build/tile_plan.json
```

Repeat the tile trial with a fresh name and `--plan build/tile_plan.json`.
The transfer preserves each copied branch's delay stages. Timing changes
with register load, drive strength and placement.

## Share delay cells

An edit's optional `also` array names more load pins that share the same
driver as `sink`. Edits take effect in order. A later edit on a subset of
those pins extends their branch, leaving the others at the earlier tap.
Consecutive segments can use different cell families. Combine consecutive
segments with the same family, strength and set of loads into one count.

The following commands combine identical initial delay stages on branches
of the same net. The archived plan goes from 185 cells to 162. The new plan
retains the cell sequence at every load. Sharing changes the electrical
load and routing, so rerun placement, timing and gate checks before relying
on a period. Use `--max-loads N` to limit how many original loads share a chain.

```sh
python3 scripts/trial.py --name csa_kernel --top dot4csa_wave \
  --rtl ../wave-array/rtl/dot4csa.sv --bits 32 10 0
python3 scripts/share_delays.py --build build/trials/csa_kernel \
  --plan ../wave-lab/reports/arithmetic/plans/csa5.json --out build/shared.json
python3 scripts/trial.py --name csa_shared --top dot4csa_wave \
  --rtl ../wave-array/rtl/dot4csa.sv --bits 32 10 0 --plan build/shared.json
```

## Experiment with the launch or capture clock

On a wave design, `--launch-clock-stages N` inserts `N` noninverting
`clkbuf_1` cells on the launch branch before clock-tree synthesis. The
router disables insertion-delay compensation for these trials so that CTS
can preserve the intended offset. The clock wiring audit traces every
launch and capture pin through the routed clock tree.

To delay the capture bank instead, use `--capture-clock-stages N`.
The two clock options are mutually exclusive. The [physical capture
offset experiment](../pareto/route/README.md#measure-a-physical-capture-offset)
also shows how to start from an existing placement and check the resulting
source and receiver timing.

Inspect `clock` in `trial.json` for per-corner rising-edge bounds in ps
from the input clock to each bank. Positive launch-minus-capture values
mean the launch edge is later. The raw `clock.tsv` values are in ns.
Timing already includes propagated clocks. Delaying the launch bank also
changes when the external inputs must be stable. Verify that interface
separately because the trial constrains only register-to-register paths.
The [stream input checker](../gate/launch.py) evaluates the bench's drive
schedule against each launch pin's setup and hold requirements.
The pre-filler area includes the extra clock cells. `delay_area_um2`
counts only the inserted data delays.

## Regenerate the shared controls

The following commands replace the generated `dot4` and `sll` builds. To
process just one pair, pass the same `--design` option at every step.
Use `--design parity` for the parity comparison.

```sh
python3 scripts/screen.py --guard-ps 20
route/run.sh
python3 scripts/screen.py --routed --guard-ps 20
```

The first screen maps each top. Routing reads `build/<top>/mapped.v` and writes
to `build/route/<top>/`. Rerun routing after remapping. The final screen uses
`routed.v` and `routed.spef` together and writes `timing.json` in that directory.
The `mapped.sha256` file identifies the input used for a completed route.

## What to inspect

* `openroad.log` records the tool version, placement, clock tree, final
  `ROUTE` line and extracted TT timing. The script stops on unrouted nets,
  router DRC violations or remaining antenna violations. Inspect `drc.rpt`
  and `antenna.rpt` after a routing failure.
* `routed.odb` and `routed.def` include tap and filler cells. The timing netlist
  omits those physical cells and retains clock buffers and antenna diodes.
  CTS can add dummy loads named `clkload*`. Their outputs are disconnected,
  so they can appear as unannotated drivers in the parasitic report.
* A zero router DRC count covers only the rules OpenROAD checks. In
  `v2.0-27801-ge06ca0f5f2`, warning `DRT-0349` identifies skipped
  `LEF58_ENCLOSURE` rules without `CUTCLASS` on `mcon` and `via` through
  `via4`. This flow does not run foundry DRC or LVS.

## Comparison assumptions

The default floorplan uses a 150 µm square die and a nominal 130 µm square
core. A trial with `--core-um` keeps the 10 µm margin on all four sides.
OpenROAD snaps rows to the site grid and places pins independently for each
top. The flow preserves mapped data paths and builds a clock tree at TT
(25 °C, 1.80 V). Only explicit plan edits change the mapped data paths.
The 10 ns clock with a 0.1 ns input transition sets a reference for
register-to-register timing. I/O delays are unconstrained.

OpenRCX extracts one interconnect model from `sky130hd.rcx_rules` at index 0.
The routed screen propagates clocks and reuses that SPEF at TT, FF
(−40 °C, 1.95 V) and SS (−40 °C, 1.40 V). These corners vary cell delays
while keeping the extracted interconnect fixed. They leave RC variation and
hot-temperature timing untested.
