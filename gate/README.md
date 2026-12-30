# Check which launch reaches the routed register

Use a continuous stream of 10,000 inputs to distinguish two-cycle capture
from a receiver that has already sampled the next word. Run from
`wave-physical` with Python 3.10+, OpenSTA and the same `SKY130HD` directory
used for routing. The [CAE launcher](../../wave-lab/README.md#run-vcs-on-cae)
compiles one VCS binary per selected corner and retrieves the logs.

For a new `_wave` block, supply a [port manifest and input/answer pairs](custom/README.md).
The custom bench supports unequal port widths and the same fixed-period
and sensor-selected clocks as the built-in designs.

## Run a routed arithmetic trial

After the [isolated routing example](../route/README.md#run-an-isolated-comparison),
export the repaired carry-save dot product and run three cases.

```sh
python3 -B gate/trial.py build/trials/example/route/dot4csa_wave csa2 \
  tt:3000:2 ff:2000:2 tt:9000:1
../wave-lab/scripts/cae.sh wave-gate csa2
```

Each case gives the corner, period in ps and expected latency in clocks.
The first two check two-cycle capture. The last tests the same layout at
a period long enough for one-cycle capture. For the negative control, use
a separate name and set `tt:9000:2` as the only case. Expect a nonzero
exit with the first wrong output at launch 0. VCS stops at a fatal error,
so subsequent cases in that invocation would not run.

The [pulse diagnostic](inertial/README.md) flags two branches on this layout
at 3000 ps TT even though the test stream passes. Use `tt:3050:2` to
exercise a point with positive margin in that diagnostic. To test a layout
with a window in every corner, use the same routing example with the
[`csa5` repair](../../wave-lab/reports/arithmetic/plans/csa5.json) in a
fresh build. Its [three gate tests](../../wave-lab/reports/arithmetic/gates/csa5.json)
use `tt:3200:2 ff:2000:2 ss:12800:2`. Each case runs at a fixed period.
The bench does not switch clocks in flight.

[trial.py](trial.py) writes `build/gate/<name>/`. Choose a separate name
for each comparison. It checks routed input hashes, repeats OpenSTA with
the [tagged cell library](models.py), requires the original endpoint
timing, and verifies SDF driver/load pairs and conditional propagation
arcs against the netlist and digital models. The export covers all three
libraries. Only requested corners run in VCS. For a
[matched energy comparison](../power/README.md), add `--power` to a
single-case export.

At the FF corner the library can extrapolate a negative delay at the open
output of a clock-tree dummy. The exporter omits that cell's propagation
arc only when the netlist connects just its input `A`. It lists the
disconnected outputs under `omitted_open_outputs` in the corner's
annotation record. The load and input wire remain in the clock tree.

Look in the printed `build/vcs/run.*/` directory for the following files.

* `summary.log` records compiler version, each simulation and the independent
  D-pin checks. A passing two-cycle test needs 10,000 matching captures
  on every bit. The bench also counts disagreements with the other
  latency on the 9,998 overlapping comparisons.
* `manifest.json` lists launch and capture instances in bit order, the
  stimulus seed, input hashes, wire counts and annotated cell arcs.
  `cases.json` gives the expected periods and latencies. The launcher
  checks the staged hashes and rejects SDF errors and warnings.
* `<corner>_<period>_stimulus.log` records each drive as
  `W <time_fs> <launch_id> <packed_input_hex> <expected_output_hex>`.
  The input is `{b,a}` for dot products and Hamming counts, `{cols,rows}`
  for the 2×2 tile, or `data` for parity. Arithmetic starts with alternating
  zero and full-scale results, walking ones and zeros, and opposing changes
  before a seeded xorshift sequence.
* Each `<corner>_<period>_bit<i>_events.log` uses the
  [receiver trace format](#read-the-receiver-trace) for one output.
  The [generated bench](stream_tb.sv.in) checks each launch D on its own
  rising edge, counts each receiver clock separately and checks Q at 90%
  of the period after each edge. It writes `E` at that same offset after
  the last capture. The next input is driven half a period after bit 0's
  receiver edge. Each `C` records the expected bit, independent of the
  observed D transitions.
* Each input's monitor writes `LAUNCH <bit> <first_fs> <last_fs> <count>`
  in `<corner>_<period>.log`. The bench checks the spacing of all 10,000
  local rising edges. The checker traces each clock path through its SDF
  wires and buffers to verify the first and last arrival times.
* [check.py](check.py) recomputes the arithmetic from the recorded inputs,
  checks the exact clock arrival from SDF and tests each D transition against
  the corresponding setup and hold budgets. It adds uncertainty to each
  budget, clamps negative results to zero and rejects changes coincident
  with capture. `pin_checks.json` records the margins, transition counts
  and first identified failing launch. A fatal error can leave a partial
  trace. Retain the simulation log for the Q mismatch. On a registered
  reference the independent D traces cover the final outputs. Use the
  routed timing report for setup and hold at intermediate registers.

Run `python3 -B -m unittest discover -s gate` to exercise the model and
trace checks locally. The [pulse and delayed-event fixtures](fixtures/README.md)
provide short CAE traces for [continuous replay](../../wave-eda/replay/README.md).

## Check the sensor's clock presets

Use a routed tile and its three timing reports to check each selected
period in isolation. For example, with the `tile_joint2` route available,
run from `wave-physical` and choose a fresh export name.

```sh
route=build/trials/tile_joint2/route/tiledcsa_wave
name=tile_presets
python3 -B gate/trial.py "$route" "$name" --preflight
python3 -B ../wave-eda/calibration/autotune.py "$route" --gate "build/gate/$name" \
  --sensor sensor/results.json > build/tile_presets.json
python3 -B gate/trial.py "$route" "$name" --table build/tile_presets.json
../wave-lab/scripts/cae.sh wave-gate "$name"
```

Preflight exports all three propagation SDFs and records the strict
[directional pulse floor](inertial/README.md) per corner in
`directional.json`. The [table generator](../../wave-eda/calibration/README.md)
requires a guarded period in every corner. If it exits nonzero, inspect
`errors` in its JSON before proceeding. The `--table` step regenerates
the selection, checks the input hashes and verifies launch setup and
hold at each period before writing `cases.json`. To use a different
sensor build, give both commands the same `--sensor` path. Expect three
passing 40-bit checks at 4800, 3100 and 18200 ps for TT, FF and SS
on this tile. To test startup, lock and
recalibration with no period argument, use the
[combined sensor and tile simulation](../closedloop/README.md).

For a [variation-aware table](../../wave-eda/calibration/README.md#reserve-margin-for-on-chip-variation),
`--table` reuses the table's `ocv_ppm` setting when verifying the selection.
VCS applies the original SDF for the selected corner. To simulate a specific
change in delays, use [a separate synthetic export](#reproduce-a-spatial-delay-failure).

For a manual period, inspect input margins with
`python3 -B gate/launch.py build/gate/tile_presets tt 4800`. Substitute
the export, corner and period for your test. A delayed launch clock can
miss input hold even when the data path meets timing. The checker uses
the half-period drive schedule and the original timing checks in
`tt/raw.sdf`. It requires an export with `raw_sdf_sha256` in the manifest
and exits 1 if a margin fails.

## Reproduce a spatial delay failure

Starting from the same nominal export, generate two independent SS cases.
The [spatial delay model](../../wave-eda/replay/variation.py) scales each
cell propagation delay above the DEF die midline by 0.95. Wire delays and
the nominal receiver setup and hold budgets stay fixed. This is a synthetic
sensitivity test. It has no measured probability or foundry derating model.

```sh
python3 -B gate/derate.py tile_presets ss upper -5 18200 17650
```

Run `../wave-lab/scripts/cae.sh wave-gate <printed-name>` separately for
each name. The new directories include the altered SDF hash prefix.
`manifest.json` records the original export, layout hash and transformation
under `synthetic`. The script refuses to overwrite existing trials.

At 18200 ps the example fails on bit 16 at launch 142. The D input falls
90.859 ps before capture and Q returns 0 instead of 1. At 17650 ps all
40 bits pass the 10,000-word stream with the same altered delays. This
second point requires finer resolution than the default 100 ps preset grid.

## Trace a filtered pulse

For the [`hdall50` layout](../../wave-lab/reports/arithmetic/plans/hdall50.json),
trace both sides of the last delay cell to investigate a failure inside
the SS timing window. Run this case separately because it intentionally
fails.

```sh
python3 -B gate/trial.py build/trials/hdall50/route/small_hd_wave hdall50_trace \
  ss:3900:2 --probe _31_/X --probe wp_delay_0_0/A --probe wp_delay_0_0/X --probe _32_/D
../wave-lab/scripts/cae.sh wave-gate hdall50_trace
```

Each `P <time_fs> <instance/pin> <bit>` in `ss_3900_probe.log` records
an internal transition. The low pulse at `wp_delay_0_0/A` lasts
1,353,234 fs, shorter than the 1,485,529 fs falling delay. The output
stays high. At 831,175,309 fs, `_32_/D` still holds 1 when launch 198
requires 0. The static setup, hold and internal separation checks alone
miss this digital pulse cancellation.

## Reproduce the original parity control

Run the [parity routing flow](../route/README.md) through the routed screen
first. From `wave-physical`, keep `SKY130HD` set to the same Liberty directory
and use the sibling `wave-lab` checkout to run VCS on CAE.

```sh
python3 gate/export.py
../wave-lab/scripts/cae.sh wave-physical
```

The exporter writes `build/gate/{tt,ff,ss}.sdf`. The CAE helper prints the
local log directory under `build/vcs/`. Look for four `PASS parity_gate_tb`
lines in `summary.log`. VCS compiles one binary per corner and runs each
period separately.

| Cell corner | Period (ps) | Launch sampled on capture edge i |
| --- | ---: | --- |
| TT | 900 | i − 2 |
| FF | 570 | i − 2 |
| SS | 3576 | i − 2 |
| TT | 2000 | i − 1 |

The slow TT clock is a negative control for two-cycle capture. The next
word reaches the receiver before the intended capture edge. Each case must
match its expected launch for all 10,000 words and disagree with the other
latency at least once. The different periods test separate operating points.
They do not establish a common clock period across corners.

To sweep both edges of each parity interval, use the generated bench.
This run intentionally exits 1 on the three cases 1 ps below the
lower bound. Their Q samples still match, but the first falling D
transition inside the setup budget occurs at launch 2967 for TT and FF
and launch 644 for SS. The same stream passes 1 ps above each upper
bound. Those samples do not extend the static window.

```sh
python3 -B gate/trial.py build/route/parity_wave parity_edges \
  tt:900:2 ff:600:2 ss:3600:2 tt:2000:1 \
  tt:774:2 tt:1029:2 ff:491:2 ff:656:2 ss:3515:2 ss:3637:2 \
  tt:773:2 tt:1030:2 ff:490:2 ff:657:2 ss:3514:2 ss:3638:2
../wave-lab/scripts/cae.sh wave-gate parity_edges
```

## How the test works

The stream starts at zero, flips one more bit per clock through all 64 bits,
then uses a deterministic xorshift sequence. The bench counts rising edges
on the routed capture flop (`_126_/CLK`), so clock insertion does not offset
the word index. It drives the next input half a period after each edge and
checks the launch bank and result three quarters of a period after the edge.
Both checks run after clock-to-Q delay. A different mapping must preserve
the `data_q` bus and capture instance references or update the bench.

The [exporter](export.py) checks the routed input hashes and reuses the
[screen constraints](../scripts/measure.tcl). Each XOR and XNOR input has
two Liberty arcs. A temporary Liberty copy tags them with `sdf_cond` so VCS
selects the correct arc for the other input's value. The resulting endpoint
timing must match the original `paths.tsv`. Delays stop at capture Q.
The exporter omits the short wire from Q to the top-level output because VCS
applies that wire's delay to Q itself. Check `compile_<corner>.log` for
SDF warnings. The `TFIPC` warnings on `clkload*` are expected for open dummy
outputs.
The corner logs give the measured clock insertion and capture-to-result delay.
The bench rejects clock insertion and capture delays near the 1 ps defaults
in the [cell models](cells.v).

## Read the receiver trace

The helper passes `+trace=<corner>_<period>_events.log` to record receiver
events for each case. For example, `tt_900_events.log` contains the two-cycle
TT trace. Times are integer femtoseconds from the start of the simulation.

| Record | Meaning |
| --- | --- |
| `D <time> <bit>` | A change at `_126_/D`, including warmup and glitches |
| `C <time> <index> <bit>` | Rising edge at `_126_/CLK` with a valid capture. The bit gives the expected parity of the data word launched at the zero-based index. |
| `E <time>` | End of observation, three quarters of a period after the last capture |

After log transfer, the [pin checker](../../wave-lab/scripts/verify_trace.py) compares
the D transitions with the expected bit, clock spacing and per-transition setup
and hold budgets. It writes `pin_checks.json` next to the logs and exits nonzero
on a missing launch, incorrect value, incomplete trace or timing violation.
The bench separately checks the actual result after clock-to-Q delay.

## Model limits

This is a propagation experiment. It uses the maximum SDF delay per arc
with one extracted interconnect model across the three corners. The SDF omits
timing checks. Static timing supplies the margins and clock pulse floor.
The VCS logs report `+pulse_r/100` and `+pulse_e/100` for digital pulse
filtering. These models cannot predict metastability or analog pulse
rejection. Matching this stream does not establish signoff.
