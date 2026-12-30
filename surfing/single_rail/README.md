# Send a four-product dot through single-rail FAST gates

For a new combinational top, use the [single-rail RTL compiler](GENERIC.md)
to choose the logic, relay banks and pulse timing from the source files.

The mapper cuts [the unsigned dot product](../../../wave-array/rtl/dot4.sv)
into cones of ordinary SKY130 HD logic. Each value travels on one
wire. Only the [pulse relays](pulse_cell/pulse_relay.spice) at a cut
receive FAST. The chosen design has 24 internal relays and 10 output
relays. It contains no data latches or flip-flops.

For the [balanced dot comparison](BALANCED.md), the compiler also balances
the paths from the primary inputs to the first FAST bank. That comparison
varies the arithmetic mapping, FAST locations and number of pulse banks.
The [routed 2×2 tile](TILE.md) shares the lean two-bank design's
operand inputs and pulse roots across four dots and reads all 40 bits together.

To [search near a 1 ns launch interval](OPTIMIZE.md), start with the
split-carry dot and vary the data paths and pulse trees. The [results](RESULTS.md)
show which trials passed the fixed-read tests and where faster schedules failed.
Run `make single-rail-check` from `wave-lab` to verify the saved evidence offline.

## What the window does

At the start of a word, FAST releases the precharge transistor and
weakly biases the output upward. A shorter evaluation pulse, E, connects
the data-controlled discharge path. A high input discharges the dynamic
node and produces a high output. A low input leaves that node charged.
When E falls, a series transistor isolates the node from further input
changes. FAST falling recharges the node and returns the output to zero.

For example, two consecutive ones must produce two separate pulses.
Two consecutive zeros can keep X low the whole time. Sampling X alone
cannot distinguish an intended zero from a missed one. The
[checker](pulse_check.py) follows each launched word through every
boundary, measures the local E and FAST edges and compares X to its
expected value. It also checks reset and the ten output ports after
their wires. A correct final sum cannot excuse an internal timing failure.

Each bank has two externally timed roots feeding separate routed
two-level buffer trees. Their phase offsets travel with the word, so a
later bank can evaluate after the next launch. The supply measurement
includes both trees, the pulsed gates, path delays and ordinary logic.
It excludes the ideal root sources, input drivers and an external
receiver. The experiment tests scheduled sampling and pulse restoration.
It does not establish that a physical pulse generator tracks the data
as process, voltage or temperature change.

## Choose the boundaries

1. [Map](map.py) the products and sum into one static network. For a
   given stage count and maximum depth, a minimum cut charges once for
   each wire crossing a boundary, regardless of fanout. ABC checks the
   emitted arithmetic against the RTL with each relay treated as a wire.
2. [Balance](balance.py) the paths between banks with the
   [wave optimizer](../../../wave-eda/balance/README.md). Its delay chains
   attach to individual load pins. Recompute min and max arrivals with
   the added loads and repeat the arithmetic check.
   The original sweep used `skip_first=True` to focus on the return to
   zero between banks. Use `--first-spread-ps` in the screen to set an
   independent target for the input paths.
3. [Screen](screen.py) the [bank counts](evidence/scan.json) and
   [two-bank depths](evidence/depth.json) by the product of cell area
   and estimated launch period. The first pass assumes ideal wires,
   1.8 fF relay inputs and a 200 ps evaluation pulse. It estimates the
   cost of an early return to zero as well as a late data transition.
4. [Route](route.py) the selected circuit. Check placement, supplies,
   every signal pin, routing violations and antennas before using the
   extracted SPEF. [Schedule](pulse_schedule.py) the two pulse trees
   from their leaf delays and the data path bounds. The routed simulation
   uses the extracted relay transistors and individual wire resistances,
   grounded capacitances and coupling capacitors.

The selected depth limit is 14. Adding four delay cells cost
40.04 µm² and moved the earliest estimated arrival in the second cone
from 53 to 277 ps. Its latest arrival stayed at 1,666 ps. The [screen](evidence/depth.json)
therefore preferred this cut over the same cut with no padding.

| Function | Cells | Area (µm²) |
| --- | ---: | ---: |
| Ordinary logic | 433 | 2,325.98 |
| FAST relays | 34 | 467.95 |
| FAST and E distribution | 14 | 105.10 |
| Path delays | 4 | 40.04 |
| Total | 485 | 2,939.07 |

## From static estimates to measured windows

The [routed dot](evidence/route.tar.xz) occupies 5,990.75 µm² of rows,
including empty sites. OpenROAD reported a connected layout with zero
routing and antenna violations. The transient uses 1,450 wire resistors,
1,766 ground capacitors and 2,044 coupling capacitors on 521 signal nets.
Each output drives an additional 6 fF. The relay has extracted device
geometry and internal capacitors. The ordinary cells use the reference
transistor models with estimated junction geometry.

The routed estimate uses a 250 ps E pulse, a minimum 110 ps lead on
FAST and estimated D, E and FAST input loads of 1.4, 1.4 and 3.4 fF.
OpenSTA gives a 2,808 ps minimum period with those assumptions.
At 2,850 ps, all eight training sums matched, but 168 reset deadlines
extended into the next FAST window. The first bank actually returned
to zero within 421.5 ps of the source falling edge. This trial supplies
calibration data and earns no performance point.

The [calibrator](calibrate.py) centers the first evaluation inside the
observed common data interval. It adjusts the second evaluation and the
first reset to leave margin on both sides of evaluation and between
successive pulses. It takes only the eight [carry inputs](../compile_dot/fast/carry.hex).
The next trial keeps the E width, FAST lead, 30 ps data guard and
5 ps maximum simulation step. Its period of 2,460 ps targets three
times the launch interval of the routed Weak dot. This is a workload
measurement below the static estimate. The tests do not cover all
operand transitions, other corners or clock jitter.

| Bank | FAST rise (ps) | FAST high (ps) | E rise (ps) | E high (ps) |
| --- | ---: | ---: | ---: | ---: |
| Internal | 1,585 | 2,023 | 1,695 | 250 |
| Output | 3,408 | 1,432 | 3,518 | 250 |

Times are relative to each word's launch. In particular, the output
bank evaluates after the following word has already entered the dot.

## Routed results

The [measurements](evidence/results.json) cover TT at 1.8 V and 25 °C.
A single-rail dot passed all eight training words. The read stayed
fixed at 4,508.651 ps for [12 fresh words](../compile_dot/fast/fresh.hex)
and [six more words](../compile_dot/dot4_wave.hex), including 0 → 900
and two identical results of 471. The narrowest data margin at any
evaluation pin on fresh words was 109.12 ps. The outputs had at least
565.65 ps of margin on both sides of the read.

| One routed dot | Weak | Single rail |
| --- | ---: | ---: |
| Period (ps) | 820 | 2,460 |
| Read delay (ps) | 1,990 | 4,508.651 |
| Rate (Gdots/s) | 1.220 | 0.407 |
| Cell area (µm²) | 10,482.55 | 2,939.07 |
| Core area (µm²) | 21,958.56 | 5,990.75 |
| Rate per core area (Gdots/s/mm²) | 55.54 | 67.86 |
| Power during occupied periods (mW) | 61.28 | 4.81 |
| Energy per occupied period (pJ) | 50.25 | 11.83 |

Both columns use the same 12 fresh words. Power integrates VDD current
over complete launch periods after the first read, nine for
[Weak](../compile_dot/fast/routed.json) and ten for single rail.
The diagrams in the [surfing chart](../../../wave-lab/build/pareto.html#surfing)
project four copies onto the tile axes using cell area. The inspector
gives the per-dot measurements above, including routing whitespace.

**At equal aggregate throughput**, three interleaved copies would
produce one result every 820 ps. Scaling the single-dot measurements
gives 17,972.24 µm² and 14.43 mW, 18.2% less core area and 76.5%
less power than one Weak dot. The projected density gain is 22.2%.
This assumes each copy sees the same switching activity. The three-copy
layout, input distribution, output sampling and interleaver have not
been implemented. Weak has stored outputs. Single rail needs its
receiver to sample within the valid pulse window.

## Reproduce the dot

Run from `wave-physical`. Use the [OpenROAD environment](../../route/README.md),
Python 3.10 or newer with NetworkX and SciPy, Yosys with ABC, OpenSTA
and ngspice with KLU. The [reference models](../reference/README.md) and
[relay layout](pulse_cell/README.md) describe the device views.
The following commands rebuild the selected cut and route it at
the same target utilization as [Weak](../compile_dot/fast/README.md).

```sh
w=$(mktemp -d)
python3 -B -m surfing.single_rail.screen "$w/map" --banks 2 --depth 14 --spread-ps 1500
v="$w/map/b2d14s1500"
python3 -B -m surfing.single_rail.route "$v" --util 0.47826086956521746
```

To use the exact [saved routing](evidence/route.tar.xz) instead, extract
the design into an empty directory. The archive contains the mapped
netlist, proof inputs, balance plan, placed cells, routed DEF, coupled
SPEF, custom relay views and route audit inputs.

```sh
w=$(mktemp -d)
v="$w/dot"
mkdir "$v"
tar -xJf surfing/single_rail/evidence/route.tar.xz -C "$v"
```

To compare the other cut locations and path delays, run both sweeps in
fresh directories. These commands perform static estimates and arithmetic
checks. They do not run the router or ngspice.

```sh
python3 -B -m surfing.single_rail.screen "$w/scan" --banks 2 3 4 5 6 7 8 \
    --spread-ps 900 1200 1500
python3 -B -m surfing.single_rail.screen "$w/depth" --banks 2 \
    --depth 12 13 14 15 16 17 --spread-ps 1350 1500
```

## Replay the timing checks

The 2,850 ps calibration run returns status 1 because its planned
reset interval overlaps the next window. Inspect the recorded result
before calibrating. The next command rejects a calibration with data,
pulse or arithmetic errors. It calculates a new schedule from the
training trace and runs the eight training words again. A passing
training burst fixes the read delay for the 12 fresh inputs.
The final command tests the separate six-word burst.

```sh
python3 -B -m surfing.single_rail "$v" "$w/sr_train2850" --period 2850
python3 -B -m surfing.single_rail "$v" "$w/sr_train2460" --period 2460 \
    --calibrate "$w/sr_train2850/training"
python3 -B -m surfing.single_rail.challenge "$v" "$w/sr_train2460"
```

Each trial writes `schedule.json` and `results.json`. Each burst has
its own deck, model hashes, transient and measurement report. Append
`--measure-only` to remeasure an existing run and verify its inputs.
From `wave-lab`, run `make surfing-tests` for the offline circuit
checks and `make pareto-check` to check the comparison.
