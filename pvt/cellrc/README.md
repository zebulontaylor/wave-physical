# Measure the effect of wiring inside the delay cells

At TT, 25 °C and 1.80 V, adding extracted cell parasitics to the
[two-tap transistor model](../analog/README.md) changes its request from
code 1 to code 2. The far tap rises at 12.37 ns instead of 9.01 ns. It
misses the first 10 ns reference capture. The
[Liberty result](../taps/results.json) puts the same edge at 11.84 ns.
The change comes mostly from wiring inside the 21 delay cells.

The [four-tap comparison](#compare-four-tap-readings-with-the-preset-tables)
also finds a case where both probe directions agree on a valid lookup
row but its period lies outside both designs’ Liberty grids.

## Isolate one delay stage

The [stage comparison](stages.csv) drives each cell with a linear ramp
and a capacitor at the output. Each pair of inputs comes from the
diagonal of the cell's Liberty table at zero-based indices 1, 2 and 3.
The delays run from 50% of the input swing to 50% of the output swing.
At TT the middle point for `dlygate4sd3_1` uses a 53.1329 ps input slew
between 20% and 80% of supply and 3.38201 fF of external load.

| Cell model | Rise (ps) | Fall (ps) |
| --- | ---: | ---: |
| HD schematic with 0.29 µm diffusion extensions | 424.60 | 429.71 |
| Extracted junction areas and perimeters | 421.58 | 426.68 |
| Extracted junctions and internal capacitances | 568.61 | 572.25 |
| Liberty | 543.04 | 556.66 |

The three internal nodes of [the delay cell](monitor.spice) have
1.068, 1.177 and 0.920 fF of incident wiring capacitance. Those sums
count a capacitor at both ends. One 0.411 fF capacitor connects the
second and third nodes, which switch in opposite directions. The deck
keeps that capacitor between the nodes. The comparison uses the same
BSIM4 models in all three transients and a 2 ps maximum step. It also
reports output slew and includes `inv_1`, which inverts the input edge.

At SS, −40 °C and 1.40 V, the extracted delay cell is slower than
Liberty. At 100 ps input slew and 4.34144 fF load the rising delays are
2,339 and 1,966 ps respectively. The falling delays are 2,460 and
2,133 ps. A single correction factor would hide differences across
processes, voltages, cells and polarities.

## Read the two-tap results

The [two-tap sweep](results.csv) retains the schematic experiment's
clock tree, lumped SPEF loads, 3 fF tap loads and probe schedule. It
replaces all four cell types, including the flops. Each delay below
runs from the local clock on the launch cycle to a 50% crossing at the
far D pin. The readings use the actual output flop Q. A pair of
indices gives the first capture of the new level at near and far taps.

| Process | °C | V | D rise / fall (ps) | Indices | Request |
| --- | ---: | ---: | ---: | ---: | --- |
| FF | −40 | 1.95 | 8247 / 8286 | 1, 1 | 1 |
| TT | 25 | 1.80 | 12367 / 12354 | 1, 2 | 2 |
| TT | 100 | 1.80 | 12539 / 12550 | 1, 2 | 2 |
| SS | −40 | 1.76 | 17393 / 17275 | 1, 2 | 2 |
| SS | −40 | 1.60 | 25489 / 25386 | 1, 3 | 2 |
| SS | −40 | 1.40 | 52352 / 52066 | 2, 6 | Fault |

At SS and 1.60 V the second capture would separate SS from nominal TT.
At SS and 1.76 V both directions produce the same [six tap readings](events.json)
as TT. At SS and 1.40 V the far tap changes after capture 5, too late
for the controller's settling test. [Repeating TT and SS, 1.40 V](refine.csv)
at a 20 ps maximum step instead of 40 ps preserves both decisions.
The sweep excludes FF at −40 °C and 1.76 V because the DC solver gave
a convergence warning before the transient.

## Compare four-tap readings with the preset tables

The [four-tap experiment](four.py) uses the [short route](../monitor/README.md)
and the same 3 fF loads and ideal sources as the two-tap run. A 100 MHz
reference launches a transition after 13 cycles at each probe level.
For a launch at edge `n`, reading `k` is the tap flop’s Q sampled on the
root clock at `n + k + 1`. Both bracketing samples must be within 10%
of the same rail. Each output contributes ten reads per transition.

Each point uses one rising and one falling probe. A matching
history identifies a candidate for the [controller](../../../wave-array/calibration/pvt/README.md).
It takes a second matching pair for the controller to request a clock.
A second pair cannot rescue a first pair that has eliminated every
lookup row.

The [five spot checks](four.csv) use a 40 ps maximum step. Each row
below gives the same reading on both probes. The periods are in ps,
tile first and binary dot product second.

| Process | °C | V | Liberty | Q reading | Candidate periods | Grid membership |
| --- | ---: | ---: | --- | --- | --- | --- |
| FF | −40 | 1.95 | 1111 | 1111 | 2100 / 1900 | Inside both |
| TT | 25 | 1.80 | 1122 | 1122 | 3000 / 2800 | Inside both |
| SS | −40 | 1.60 | 2233 | 2233 | 6700 / 6000 | Inside both |
| SS | −40 | 1.44 | 3345 | 3445 | 12400 / 11300 | Outside both |
| SS | −40 | 1.40 | 3445 | 4556 | No row | — |

At 1.44 V, [tap 1](four.json) crosses half supply at 33.869 ns on
the rise and 33.532 ns on the fall. It changes at capture 4, one
cycle later than Liberty predicts. Both probes fit code 9, the
preset for 1.40 V. The lowest D guard is still +916 ps. The
candidates exceed the respective 1.44 V grid maxima of 11400 and
10100 ps. This compares two timing models. It does not establish
a failure in a transistor simulation of either datapath.

Read the [saved events](four.json) and CSV summaries together.

* `capture_indices` lists the first capture of each new level, nearest
  tap first, then repeats that order for the next probe. Each index
  comes from the last rising local clock before Q crosses half supply.
* `history` reports `unknown` for an indeterminate read, `disagree`
  if the normalized histories differ, and `no row` if they agree but
  match no unique preset. A `match` selects a candidate using the
  actual Q reads, independent of the D margin.
* `d_guard_ps` measures separation of the 10–90% D transition from
  the two surrounding capture edges. It subtracts 20 ps plus 15 ps
  per elapsed reference cycle on each side, then takes the minimum.
  A negative value flags a close transition even if Q later settles.
  This diagnostic excludes library setup and hold and cannot bound
  metastability. `q_spare_ps` measures the smallest time from Q
  reaching its new rail band to the next controller read.
* The two grid columns compare a candidate against each design's
  [Liberty period grid](../datapath/README.md).

The [intermediate supplies](intermediate.csv) have no matching Liberty
library. At SS, −40 °C and 1.52 V, both transitions give `3334`, which
has no row in either table for this route. At FF, −40 °C and 1.85 V,
the last D crosses half supply at 9.840 and 9.937 ns. The flop captures
the rise on cycle 1 and the fall on cycle 2. A lookup based only on
50% D crossings would miss the disagreement. The falling D reaches
the low band 47 ps before the first edge. It fails the old-value
separation test for capture 2, giving a −121 ps D guard.

The [20 ps repeats](four_refine.csv) at SS and −40 °C retain the
40 ps readings at both 1.40 V and 1.52 V. At 1.40 V the falling
transition on tap 1 straddles capture 4. The D guard changes from
−143 to −155 ps and Q changes on capture 5 in both runs. At 1.52 V
the guard stays positive, at +116 and +107 ps. The controller still
cannot choose a preset there because the reading is absent.

## Use the extracted views

[Magic extraction](extract.py) imports individual GDS cells from the
[pinned HD revision](https://github.com/fossi-foundation/skywater-pdk-libs-sky130_fd_sc_hd/tree/9cb2d7cb8ed4619094263614039a61b6b2d22a88).
Each finger must match the schematic's device type, width, length, gate,
bulk and unordered diffusion nets. The generator keeps the schematic
port order and the extracted diffusion geometry and coupling. Use
`.option scale=1u` and the [shared model bins](../../surfing/reference/README.md#model-the-cells-and-wires)
with these views. Each file defines distinct cells.

| File | Cells |
| --- | --- |
| [monitor.spice](monitor.spice) | Two-tap monitor including `dlygate4sd3_1`, `inv_1`, `dfxtp_1` and `clkbuf_4` |
| [delay.spice](delay.spice) | Two additional `dlymetal` cells for the short four-tap chain |
| [mixed.spice](mixed.spice) | Additional `dlygate4sd1_1` for the mixed delay chains |
| [oscillator.spice](oscillator.spice) | Clock inverters, NAND, AND and AND-OR-invert |
| [clock.spice](clock.spice) | `clkdlybuf4s25_1` |
| [tile.spice](tile.spice) | Remaining tile logic, clock cells and `dfxtp_2` |

The four 360 nm pass devices in each flop still use standard NFETs.
The decks omit distributed cell resistance and coupling across cell
boundaries. Routed SPEF totals remain grounded lumped capacitors.
These comparisons test sensitivity to the transistor model. They cannot
determine which model predicts silicon or bound metastability.

## Rebuild and check

Run the offline checks from `wave-physical` with Python 3.10 or later.

```sh
python3 -B -m unittest discover -s pvt/cellrc
```

To rebuild the SPICE views, run the
[Magic setup](../../surfing/layout/README.md#rebuild-and-check) first.
The extractor checks the Magic version and SKY130A rule hashes, downloads
the individual GDS files and compares each regenerated view with its
saved counterpart.

```sh
nice -n 10 python3 -B pvt/cellrc/extract.py
```

For new simulations, use ngspice 45.2 with KLU and the
[pinned timing libraries](../lib/README.md). The isolated stages need
no routed inputs. The two-tap and four-tap runs need the matching
`build/sensor/monitor1` and `build/pvt/monitor/tap4b` routes. Use a
new run name for each sweep.

```sh
nice -n 10 python3 -B pvt/cellrc/stage.py
cmp pvt/cellrc/stages.csv build/pvt/cellrc/stages/stages.csv
nice -n 10 python3 -B pvt/cellrc/sweep.py two_taps
nice -n 10 python3 -B pvt/cellrc/four.py four_taps
```

Look in `build/pvt/cellrc/` for the results, decks, simulator logs and
binary waveforms. Each simulator process uses one thread. The FF
four-tap decks use `.option gminsteps=0` to start with source stepping
after the initial DC solve fails. The checker rejects runs with
simulator warnings or errors.
