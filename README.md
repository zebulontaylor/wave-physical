# Screen a wave-pipelined region

The [4×4 weight-stationary array](../wave-lab/reports/ws4/README.md) compares registers at every PE, at 2×2 and 4×4 group boundaries, and inside pipelined column dots.

The [INT8 array comparison](../wave-lab/reports/int8/fast24/README.md) routes a registered systolic array and a single-rail version with pulsed multiplier banks. It tests one lane and two interleaved copies of each layout.

Compare two implementations of the same logic with one input launch per clock.
The `*_pipe` baseline registers the midpoint. The `*_wave` candidate removes
that register bank and keeps the launch and capture flops. The timing screen
asks whether the receiver can safely capture an older launch.

Start with the [routed arithmetic results](../wave-lab/reports/arithmetic/README.md)
to compare delay repairs with the original and retimed pipelines.
The three [frozen controls](../wave-lab/reports/sky130/README.md) use these
register boundaries.

| Design | RTL in sibling checkouts | Launch bits | Midpoint bits in baseline | Capture bits |
| --- | --- | ---: | ---: | ---: |
| `dot4` | [Four 4-bit products and their sum](../wave-array/rtl/dot4.sv) | 32 | 32 | 10 |
| `sll` | [RV32 logical left shift](../wave-rv32/rtl/sll.sv) | 37 | 34 | 32 |
| `parity` | [64-bit XOR tree](../wave-array/rtl/parity.sv) | 64 | 8 | 1 |

## Map and time the designs

Run from `wave-physical` with Python 3.10+, Yosys with ABC and OpenSTA
(`sta`) on `PATH`. The scripts use Yosys 0.59+110 and OpenSTA 2.7.0 command
interfaces. Point `SKY130HD` at the directory containing these Liberty files.

```text
sky130_fd_sc_hd__tt_025C_1v80.lib
sky130_fd_sc_hd__ff_n40C_1v95.lib
sky130_fd_sc_hd__ss_n40C_1v40.lib
```

```sh
export SKY130HD=/path/to/OpenROAD/test/sky130hd
python3 scripts/screen.py --guard-ps 20
python3 scripts/screen.py --design parity --guard-ps 20
```

The first screen runs `dot4` and `sll`. Use `--design` to run
one pair. Each top gets a separate `build/<top>/` directory. Yosys maps once
at TT, then OpenSTA reads the same netlist at all three cell corners.
Both shifters use `dfxtp_2` for the shift amount flops that drive mux banks,
including the baseline's two upper shift bits at the midpoint.

The mapped estimate uses pin capacitance, ideal clocks with a 100 ps transition
and no routed wire delays. For propagated clocks and extracted interconnect,
follow the [routing guide](route/README.md). Keep `--guard-ps 20` on the
`--routed` screen to include internal checks. Results go to
`build/route/<top>/`. The script verifies the mapped netlist hash, rejects
partial SPEF annotation and permits missing annotation only on disconnected
clock-tree dummy outputs. All cell corners share one SPEF per routed top.

## Route a repair in a separate build

With [OpenROAD configured](route/README.md), apply the
[saved branch delays](../wave-lab/reports/arithmetic/plans/b2.json) to
`dot4_wave`. Run one physical job at a time and choose a fresh name on
each retry. The trial leaves the controls in `build/route/` untouched.

```sh
python3 scripts/trial.py --name dot_retry --top dot4_wave \
  --plan ../wave-lab/reports/arithmetic/plans/b2.json
```

The [trial driver](scripts/trial.py) maps once, verifies the plan's netlist
hash and inserts delay cells at the named loads. It then places the design,
builds the clock tree, routes, extracts and repeats timing at all three
corners. The [equivalence checks](equiv/README.md) verify the branch wiring
and compare the logic before and after editing and routing. If the mapping
changes, regenerate the plan with the [balancer](../wave-eda/balance/README.md).

Inspect `build/trials/dot_retry/route/dot4_wave/trial.json` for the pre-filler
area, delay-cell count, clock loads, tool versions, hashes and period ranges.
A completed trial can report an empty range. The saved `b2` layout admits
3300 ps at TT and 2100 ps at FF. It has no two-cycle interval at SS.
Use the [arithmetic gate bench](gate/README.md#run-a-routed-arithmetic-trial)
to check a launch stream at a period inside the rerouted range.

## Calibrate the 2×2 tile

The [calibration experiment](../wave-lab/reports/calibration/README.md)
uses the routed tile and a separate [delay sensor](sensor/README.md).
Four dot products share the launch registers. Replicating a balanced
kernel changes fanout, placement and wire delay, so measure all 40
receiver pins again. Use the [same compact kernel](route/README.md#replicate-a-mapped-kernel)
for both the wave tile and its registered reference with 15 midpoint
bits per dot product. [Sharing delay chains](route/README.md#share-delay-cells)
reduces duplicate cells where several loads need the same delay stages.
Reroute each plan to check the changed loads.

The [closed-loop bench](closedloop/README.md) annotates the tile and
sensor with separate SDFs. An RTL controller reads the sensor and selects
a preset on a modeled external clock source. The [controller and bridge
routes](clock/README.md) give separate area and timing estimates. They
exclude the clock generator and wiring between blocks.

The [variation study](../wave-lab/reports/variation/README.md) tests how
far the tile's delays can move after clock selection. A separate
[ngspice experiment](surfing/README.md) tests a self-resetting AND gate
from [Winters and Greenstreet](https://www.cs.ubc.ca/~mrg/mypapers/micro03.pdf).
Their surfing technique sends a timing pulse alongside the data to speed
up selected transitions. The tile contains no such gates or pulse network.

## Check the clock period

From this directory, use the [period solver](../wave-eda/timing/README.md)
with one cycle per baseline stage and two cycles across the wave region.

```sh
python3 ../wave-eda/timing/window.py build/dot4_pipe/timing.json --cycles 1
python3 ../wave-eda/timing/window.py build/dot4_wave/timing.json --cycles 2
```

Exit code 1 means the proposed timing fails. If `min_period_ps` exceeds
`max_period_ps`, no period satisfies every supplied corner at that capture
phase. To check routed timing, use `build/route/<top>/timing.json` instead.
The solver reads data timing only. Check the clock pulse floor in
`summary.json` as well, or use the trial's combined bounds.
After screening all three pairs with internal checks, run
`python3 ../wave-lab/scripts/compare.py` to compare the candidates at each
corner and across corners. Add `--routed` for extracted results.

The default `--uncertainty-ps 20` and example `--guard-ps 20` are exploratory
margins. The solver charges the uncertainty once per check. Omitting
`--guard-ps` limits the screen to register endpoints.

## Read the timing evidence

* `summary.json` gives the physical D pin count, input hashes, TT mapped
  cell area in µm² and per-corner arrival ranges. Even for a routed screen,
  this area excludes clock-tree and layout additions. Inspect
  `<corner>/limits.rpt` for slew, capacitance and fanout violations.
* `<corner>/pulse.rpt` checks high and low width at every flop clock pin.
  The [pulse calculation](scripts/pulse.py) assumes 50% source duty, keeps
  the rise and fall delay difference through the clock tree and includes
  uncertainty in the minimum period.
* `<corner>/paths.tsv` records the worst-slack register path for each D pin,
  data transition and check. The baseline includes intermediate and output D
  pins. Primary I/O paths are outside the region. The script checks all four
  paths per pin against the mapped flop inventory, OpenSTA's pin arrivals
  and reported slacks. The 10 ns clock in `critical.rpt` supplies a reference
  for those checks. The solver computes the period independently.
* `timing.json` has separate `:rise` and `:fall` rows per D pin. Each keeps
  the early arrival with its signed hold requirement and the late arrival
  with its setup requirement. Arrival includes launch clock latency,
  clock-to-Q and the data path, minus capture clock latency. The exporter
  rounds early down and late, setup and hold up to integer picoseconds.
* With a guard, the wave screen checks every mapped combinational output.
  The earliest transition of the next wave can differ in polarity from the
  latest transition of the current wave, so each output uses the earliest
  and latest arrival across both polarities. `<corner>/internal.tsv` lists
  raw cell output arrivals in ns, ordered min rise, min fall, max rise,
  max fall. Only mapped combinational outputs enter the solver.

This static screen does not test data pulse propagation, functional sensitization,
local variation or a physical phase generator. Use the
[pulse diagnostic](gate/inertial/README.md) to select branches for gate
simulation when a short pulse can disappear inside a delay cell. Run
`python3 -m unittest discover -s scripts` to check the conversion and
coverage rules without EDA tools.

Use the [timed parity diagnostic](gate/README.md) to check which launch
the routed receiver samples. When both implementations pass at the same
clock period, [compare energy per result](power/README.md) with the same
input stream.
