# Compact the folded tile's timing and I/O cells

Use [controls.lef](controls.lef) with [controls.spice](controls.spice) for
the ten timing and interface masters in [`cut2_folded`](../area/folded_def.json).
They retain the [narrow library](../autocell/narrow.json) transistor
networks, total channel widths and port order. Use the
[folded arithmetic cells](../cell_shrink/README.md) for the other 968
instances. The new pins and obstructions require fresh placement,
routing and extraction to measure a block.

The [verified widths](controls.json) save **756 sites, or 1,891.81 µm²**.
At 2.5024 µm² per site, timing and I/O shrink from 12,682.16 to
10,790.35 µm². At the same instance counts, the tile's occupied cell area
would fall 4.31% from 43,912.12 to 42,020.30 µm². This estimate excludes
space between cells and external registers.

| Function | Masters | Instances | Sites per cell, narrow → compact | Sites saved |
| --- | --- | ---: | ---: | ---: |
| Transmitter | `surf_tx2` | 128 | 18 → 16 | 256 |
| Receiver | `surf_rx` | 40 | 16 → 15 | 40 |
| Pulse shaper | `surf_tap_240` | 48 | 9 → 7 | 96 |
| Timing chain | `inv_055`, `inv_070`, `inv_080`, `inv_095`, `inv_115` | 128 | 4 → 3 | 128 |
| Tree drivers | `inv_230`, `inv_240` | 236 | 5 → 4 | 236 |

## Device placement

The [generator](squeeze.py) rotates diffusion strips and aligns the gates
of tall PMOS devices with matching NMOS gates. Sharing a poly contact
allows each transmitter output to use one 2.50 µm PMOS instead of two
1.25 µm fingers. The well starts at 2.40 µm above ground in this cell.
The pulse shaper uses two 2.40 µm output fingers in place of three 1.60 µm
fingers. The receiver keeps all 18 devices and packs the width changes
using the [arithmetic placement rules](../cell_shrink/fold.py).

The timing inverters and pulse shaper put each body tap directly against
a supply diffusion of the same height. Both land on the same rail. The
shortest NMOS devices use a lateral offset between the tap contact and
source contact. Taller devices separate the cuts vertically. Adjacent
fingers of the same inverter share a poly contact at a 430 nm gate pitch.
The router assigns metal paths and pin positions on the original 460 nm
site grid. The three-site inverters expose both signal pads on the middle
track at different heights.

## Extracted pulse test

The [fixture](pulse.py) drives the pulse shaper, a 2.30 µm inverter, a
2.40 µm inverter and a two-pair transmitter. Each pair feeds its own
receiver. The three timing wires, four data rails and two receiver outputs
each have 6 fF of added load. The clock also drives a separate chain of
six smaller inverters with 1 fF per output. Both libraries use identical
stimuli and loads at each corner and a 1 ps maximum simulation step.

Both receivers reproduce `01101001` in all [six tests](pulse.json).
The table gives the latest time from the clock's rising half-supply
crossing to a changed output reaching the new 10% or 90% band, across both
receivers. Each lane must pulse in the expected order, reach 90% of supply
and recover below 10%. The test rejects extra receiver crossings and
samples each stored bit 95% of a period after the launch clock edge.

| Corner | Period (ps) | Narrow (ps) | Compact (ps) |
| --- | ---: | ---: | ---: |
| TT, 1.80 V, 25 °C | 640 | 522.895 | 507.416 |
| FF, 1.95 V, −40 °C | 420 | 327.964 | 316.024 |
| SS, 1.40 V, −40 °C | 2,000 | 1,586.073 | 1,532.163 |

Different branches move in different directions. At TT the six-inverter
chain takes 204.48 ps instead of 203.94 ps. The transmitter launch edge
moves about 5.6 ps earlier. The pulse test provides no operating period
for the arithmetic graph.

## Reproduce the cell checks

Run the offline tests from `wave-physical` with Python 3.10 or later.

```sh
python3 -B -m unittest discover -s surfing/io_shrink
```

For physical verification, follow the [Magic and KLayout setup](../layout/README.md#rebuild-and-check).
To run the pulse test, also install ngspice and prepare the
[shared model cache](../README.md#reproduce).

```sh
python3 -B surfing/io_shrink/verify.py
for ext in json lef spice; do
  cmp "surfing/io_shrink/controls.$ext" "build/surfing/io_shrink/controls/controls.$ext"
done
python3 -B surfing/io_shrink/pulse.py
cmp surfing/io_shrink/pulse.json build/surfing/io_shrink/pulse.json
```

Both commands take `--out DIR` to change the output root. Inspect
`controls/<master>.gds` for the masks and `controls/<master>.rows.json`
for transistor order. Magic runs full DRC before and after GDS readback
and checks that the extracted decks match. The device comparison fixes
the external pins, permits source/drain exchange and adds widths of parallel
fingers. An independent access fixture lands all signal vias on metal 3
together. The layouts and access fixtures have zero Magic errors.
KLayout reports zero markers on the 40-instance mirrored array after
[implant merging](../layout/abut.py). Other neighbours, block wiring,
supply current, antenna and density need separate checks.

## Test the new cells with the original dot wiring

The [dot test](inherited.py) keeps the signal resistors, ground capacitors
and coupling capacitors of `dot4_folded`. It substitutes the extracted
transistor decks of the 32 transmitters, ten receivers, twelve shapers and
91 inverters. By default, all 242 arithmetic and relay cells keep their routed models.
The 189 sites saved per dot change pin locations, so these are projections
on the previous wires. The `annotation.cell_area_um2` field still describes
the original routed dot.

At TT with 680 ps between launches and a 5 ps maximum timestep, the test
checks ten outputs at both 1,960 ± 20 and 2,000 ± 20 ps after each launch.
It also checks the assist pins, data rails, setup and hold of the input bits,
and the overlap of successive words. The table gives the intersection of
the sampled 10%–90% valid output intervals for all ten bits and all six words.

| Test | Common Q band (ps) | Minimum assist (V) | Minimum data peak (V) | Maximum data trough (V) | Minimum TX lead (ps) |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Original devices](../folded_rc/evidence/routed_tt680.json) | 1,832.5–2,042.5 | 1.66949 | 1.65863 | 0.06738 | 119.493 |
| [Compact controls, standard](evidence/standard.json) | 1,817.5–2,028.5 | 1.68348 | 1.66109 | 0.07396 | 128.416 |
| [Compact controls, carry](evidence/carry.json) | 1,862.5–2,026.5 | 1.68342 | 1.65536 | 0.05951 | 128.906 |
| [Compact and trimmed, standard](evidence/joint_standard.json) | 1,832.5–2,025.0 | 1.68760 | 1.66447 | 0.04485 | 124.453 |
| [Compact and trimmed, carry](evidence/joint_carry.json) | 1,877.5–2,022.5 | 1.68754 | 1.65718 | 0.04139 | 124.917 |

Both six-word bursts pass each guarded read. The last two rows also
remove boost devices from [relays and ANDs](../relay_trim/README.md).
Their projected cell area is 10,009.6 µm² per dot. In the carry case
the end of the Q band is only 2.5 ps beyond the last guarded read,
less than the maximum timestep. The separate [eight-word challenge](../rc_crosscheck/tt680/challenge_distributed.json)
exposed weak data pulses on the original route. These substitutions
have no result for that challenge.

The standard burst with compact controls gives six correct results at each guarded delay, but
reading at three periods (2,040 ps) produces two bad bits. The first is
`q0` at 3,600 ps. The smallest lead of a new partial product over the
first receiver input of the previous word is 3.316 ps. That ordering is
sensitive to numerical resolution because the lead is smaller than the
maximum timestep.

After [routing the original folded dot](../compact_route/README.md#route-the-folded-dot-without-padding-capacitors), use
fresh destination directories under `build/surfing/io_shrink`.

```sh
python3 -B surfing/io_shrink/inherited.py build/surfing/io_shrink/standard
python3 -B surfing/io_shrink/inherited.py build/surfing/io_shrink/carry --stress
python3 -B surfing/io_shrink/inherited.py build/surfing/io_shrink/joint_standard --relay-and
python3 -B surfing/io_shrink/inherited.py build/surfing/io_shrink/joint_carry --relay-and --stress
```

Each run saves `run.sp`, `run.log`, `trace.raw`, `results.json` and
`summary.json`. A failed electrical check exits with status 1. Use
`--measure-only` on the same directory to recompute the report. To isolate
a change, use `--mode io`, `--mode timing` or `--mode original` on a fresh
run. The report preserves the source route's warnings, including the
skipped via-enclosure rules without a cut class. The [source assembly](../assembly/README.md)
has two Magic square-spacing markers on metal 3. An assembly with a
different route requires its own electrical checks. The SPICE runner
rejects simulator warnings.
