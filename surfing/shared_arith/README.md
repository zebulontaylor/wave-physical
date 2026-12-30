# Reduce the area of a surfing full adder

Start with the [factored majority](majority.spice) for carry and the
[folded three-input XOR](../cell_shrink/folded.json) for sum. They
occupy **30 double-height sites**, down from 42 for the
[original generated pair](../autocell/tight.json). Both outputs retain
their timing pins. The factored pair passes all isolated pulse cases
with assistance and an eleven-word carry chain on adjacent taps. The
other option, [`sfa`](sfa.spice), shares the parity network and uses
31 sites. Its carry takes up to 226 ps at the 640 ps test point and
fails on that same chain.

## Factor the majority network

On each polarity, the original three branches evaluate
`(a && b) || (a && c) || (b && c)`. The new network implements
`(a && (b || c)) || (b && c)`. Sharing the device driven by A saves
one NMOS on each rail. Any agreeing pair can still discharge the
selected drain before the third input arrives. The assist, timed
recharge and output inverter use the original sizes. The
[folding algorithm](../cell_shrink/fold.py) packs the revised netlist
into [15 sites](factored.json), with [LEF](factored.lef) and
[extracted SPICE](factored.spice) under the same master name `smaj`.
Replace the old master in both views when testing a new placement.

Across 216 occurrences this pair would save 6,486.2208 µm² relative to
the original 42 sites per adder. Of that saving, 540.5184 µm² comes
from factoring after folding. Pin locations and input loads change.
These are cell area projections before a new route and timing checks.
The 15-site drawing leaves room for a neighboring n-well beside its
upper NMOS strip. Removing another site from that placement leaves
only 190 nm from the diffusion edge to the boundary. A flat neighboring
well needs 340 nm of clearance. A mirrored array of this cell alone
cannot detect that conflict.

## Share the parity network

The [generated `sfa` layout](shared.json) takes three dual-rail bits
and one positive timing pulse. It produces a sum on `st/sf` and a
carry on `kt/kf`.

A valid input pulses exactly one rail in each pair. Both rails go low
between words. The rising edge of `fast` releases six precharged nodes
and turns on a bias NMOS at each output. A low node in each row below
represents the indicated condition.

| Node | Condition |
|---|---|
| `v0`, `v1` | C is zero, one |
| `u0`, `u1` | B and C agree, differ |
| `gf`, `gt` | A, B and C have even, odd parity |

If B and C agree, C determines carry. If they differ, carry equals A
and the sum equals the complement of A. The carry gates implement
`kt = !(u0 || v1) || !(u1 || gf)` and
`kf = !(u0 || v0) || !(u1 || gt)`.
Only insulated gates read the six nodes. A conducting path between
the two branches of the parity network could discharge both sum drains.
With B and C present and equal, carry can rise before A arrives. All
other partial words leave both carries low. Sum waits for all three inputs.

When `fast` falls, the six PMOS devices recharge the internal nodes.
Data that stays high competes with recharge. Resetting just the sum
drains would leave a previous value on the intermediate nodes driving
carry. A previous low node can also draw charge from a sum drain as
the next path turns on. The two cross-coupled keepers retain the
unselected drain. The [switch tests](test_shared_arith.py) cover all
27 combinations of zero, one and spacer on A, B and C, assuming charged
initial nodes. The [transients](report.json) test charge sharing, rail
contention and recovery over specific input histories.

## Footprint and load

| Extracted circuit | NMOS | PMOS | Sites | Area (µm²) | Wire capacitance incident on `fast` (fF) |
|---|---:|---:|---:|---:|---:|
| `sxor3` plus `smaj` | 30 | 10 | 42 | 105.1008 | 2.73036 |
| Folded `sxor3` plus factored `smaj` | 28 | 10 | 30 | 75.0720 | 3.48446 |
| `sfa` | 24 | 18 | 31 | 77.5744 | 8.65041 |

The `sfa` carry selector uses the shorter PMOS row. Relative to the
original pair this saves 26.2% of cell area and adds two transistors. Total channel width
driven by a data rail drops from 6.0 to 2.7 µm on A and B, and from
4.5 to 1.35 µm on C. The timing input drives 9.6 µm of gates instead
of 8.0 µm. The table sums the extracted capacitors touching that pin.
Actual input charge depends on device switching and neighboring nets.

For `sfa`, only 156 of the 216 matching pairs in the [registered tile](../area/COMPACT.md)
already share a timing net. Their arithmetic footprints would shrink
by 4,294.1184 µm². Replacing all 216 would save 5,945.7024 µm² before
changing the timing trees. The other 60 pairs would need a common tap.
Both projections omit changes to placement, wiring and timing hardware.
The [folded cells](../cell_shrink/folded.json) with the original logic
already occupy 16 and 15 sites. They match this footprint and retain independent timing
pins, so these savings cannot be added to the folded layout savings.

For `sfa` the [compiler](compile.py) uses a cell-specific order of diffusion
strips. It matches every transistor to the schematic, fits the gates to
the local interconnect grid, then uses [autocell](../autocell/README.md)
for drawing, routing primitives and verification. The router uses ten
internal tracks and preserves unrelated paths when it retries a
conflicting net. Signal pins land on either of two metal 3 access rows.
The generator writes [LEF](shared.lef) and [extracted SPICE](shared.spice) after
source and GDS readback checks, simultaneous pin access and four-way
mirrored abutment. The SPICE includes junction geometry and internal
capacitances. It omits distributed resistance and off-cell wires.

## Matched pulse tests

Each isolated [ngspice case](screen.py) drives all three circuits with
identical voltage sources and equal external capacitance on each of
the four output rails. A 65-word walk covers all 64 ordered input pairs,
including repetitions. A final assist with all data rails low tests
the spacer. Delays below run from the rising assist to the rising
output at half supply. The last three columns give the latest sum and
carry in ps. Each row uses 11 fF per output.

| Corner | Period (ps) | Data / assist (ps) | Original sum / carry | Factored sum / carry | Shared sum / carry |
|---|---:|---:|---:|---:|---:|
| TT, 1.80 V, 25 °C | 480 | 180 / 244 | 106 / 84 | 108 / 83 | Failed, 32 sums and 43 carries |
| TT, 1.80 V, 25 °C | 640 | 260 / 320 | 107 / 84 | 110 / 84 | 207 / 226 |
| FF, 1.95 V, −40 °C | 420 | 170 / 210 | 66 / 52 | 68 / 53 | 129 / 137 |
| SS, 1.40 V, −40 °C | 2040 | 850 / 1020 | 319 / 267 | 328 / 264 | 552 / 678 |

At 640 ps all three circuits also pass with 6 fF and, separately, with one
input advancing 30 ps in rotation at 11 fF. Grounding just the four
bias transistor gates at 11 fF drops the worst shared carry peak from
1.748 to 1.401 V and pushes the last carry to 319 ps. Timed recharge
remains active in this control. The measured speedup demonstrates the
effect of the bias devices. These tests do not establish phase
contraction through a long arithmetic chain.

The checker requires exactly the expected half-supply crossings on
both rail pairs, a peak of at least 90% of supply, an inactive rail
below 50%, a joint low below or equal to 10% between pulses, and each
rise within half a period of its own tap. Each assist must also return
to 10% and peak at 90% or above. All monitored dynamic nodes in a cell
must reach 90% together while its assist is below half supply. For separate cells the checker
monitors the `gt/gf` drains of each. The shared cell also monitors all
four intermediate nodes that feed carry.

## Two-bit ripple test

Two extracted adders share a [schematic timing spine](../pulses/chain.py)
driven from one 680 ps root at TT. The low carry directly drives the
upper C pins. Every output rail also has 6 fF. Eleven consecutive
words include a repeated input. Ideal sources pulse the low inputs
90 ps after the root and the high operands 100 ps later per tap of
separation. All external data pulses are 300 ps wide.

| Active taps | Inverter NMOS (µm) | Wire per timing node (fF) | Shared result |
|---|---:|---:|---|
| 0, 1 | 0.95 | 1 | Low carry reaches only 1.253 V. No upper pulses. |
| 0, 2 | 0.95 | 1 | Six upper sums and three upper carries. |
| 0, 2 | 0.80 | 4.25 | All 44 data pulses pass. Weakest upper carry reaches 1.686 V. |
| 0, 2 | 0.80 | 5 | Upper dynamic nodes recharge to just 1.600 V together. |

The original pair passes all four settings. The factored pair was
tested on adjacent taps. All 44 pulses passed with a minimum peak of
1.829 V and a latest upper carry 98.668 ps after its local tap.

Each used tap has another 10 fF of padding. An unused middle tap
retains its shaper and 20 fF of padding. In `sfa`, the 4.25 fF setting lengthens the active pulses
from about 220 ps to 300 ps and leaves 19 mV of margin above the
1.62 V recharge threshold at the 3.731 ps maximum step. Repeating the case at
0.933 ps gives 22 mV of margin and all 44 pulses still pass.

This short chain tests one carry path and a tuned spine. It does not
establish tile throughput, routed timing, variation tolerance or a
fixed schedule across corners.

## Reproduce

From `wave-physical`, run the offline checks with Python 3.10 or newer.

```sh
python3 -BS -m unittest surfing.shared_arith.test_shared_arith
```

For fresh measurements use the [layout tools](../layout/README.md#rebuild-and-check)
and [pinned ngspice models](../README.md#reproduce). These commands write
the masks and extracted views under `$work/shared/` and `$work/factored/`
and the electrical measurements in `$work/report.json`. Rejected cases
remain in the report.

```sh
work=$(mktemp -d /dev/shm/shared.XXXXXXXX)
python3 -BS surfing/shared_arith/compile.py --out "$work"
python3 -BS surfing/shared_arith/compile.py --factored --out "$work"
for name in shared factored; do
  for ext in lef spice json; do
    cmp "surfing/shared_arith/$name.$ext" "$work/$name/$name.$ext"
  done
done
python3 -BS surfing/shared_arith/screen.py --work "$work" --out "$work/report.json"
cmp surfing/shared_arith/report.json "$work/report.json"
```
