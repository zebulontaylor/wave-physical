# Folded arithmetic with routed signal wires

At TT, the rerouted dot passes two six-word bursts at **680 ps**
with a common 2,000 ±20 ps read. An [independent eight-word
burst](../rc_crosscheck/tt680/challenge_distributed.json) returns all
eight sums correctly but **fails the pulse-height check**. On the
seventh launch, `n216` peaks at 1.60277 V against a 1.62 V minimum.
Both receiving pins miss the same threshold. The [flat extraction of
that burst](../rc_crosscheck/tt680/challenge_flat.json) also misses the
threshold, with a 1.61066 V peak.

The circuit launches one four-product dot every period. It uses 32 local
TX2 transmitters, 242 arithmetic and relay cells, ten receiver latches and
103 timing cells. It has no timing-tree padding capacitors. The boundary
uses ideal clock and data sources with 30 ps ramps. The first word is
held through the initial launch. Each subsequent change is centered 70 ps
after its reference launch edge. The [checker](../compact_wire/measure.py)
measures input timing at the transmitter pins, after the signal wires.

The [runner](run.py) compares the [Tight](../autocell/tight.json) and
[folded](../cell_shrink/folded.json) schematics, subcircuit pin order and
directions. It checks cell DRC, MOS graphs and GDS round trips. The preview
replaces only the arithmetic models in the [pad-free dot](../padfree/README.md).
Its SPEF still describes the old pins and placement. The new cell area in
that case is a projection.

## Rerouted dot

At a **680 ps** period a **2,000 ±20 ps** read works for both bursts
in both the distributed-wire model and the flat Magic extraction.
The [four-way read check](../rc_crosscheck/tt680/shared.json) selects
this center after intersecting the sampled Q bands. They overlap from
1,952.5 through 2,042.5 ps, leaving 22.5 ps of margin beyond the
required guard at the tighter end.

The original 1,960 ±20 ps read and the 1,950 ±20 ps alternate both
pass on the [standard flat extraction](../rc_crosscheck/tt680/folded_flat.json)
and both distributed-wire bursts. The [flat carry stress](../rc_crosscheck/tt680/folded_carry_flat.json)
misses the early read on bit 8. The fixed-read verdicts in the individual
files retain that result.

The [387-cell route](../compact_route/folded/dot4_folded.json) uses
17,476.76 µm² of rows. The simulation connects extracted transistor
models to 754 loaded signal nets. OpenRCX contributes 2,159 resistors,
2,803 grounded capacitors and 7,775 explicit coupling capacitors. The
deck retains all 1,529 sink pins. The [mask checks](../assembly/README.md)
report two metal 3 spacing markers under Magic's square-distance rule.
Magic with Euclidean distance and KLayout report none.

| Burst at TT | Common Q band (ps) | Minimum assist (V) | Minimum data peak (V) | Maximum data trough (V) | Minimum TX lead (ps) | Minimum product lead (ps) | Energy per launch (pJ) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [640 ps](evidence/routed_tt640.json) | 1,832.5–2,002.5 | 1.64276 | 1.63103 | 0.09662 | 155.695 | 32.981 | 68.511 |
| [640 ps carry](evidence/routed_carry640.json) | 1,877.5–2,002.5 | 1.64398 | 1.62593 | 0.07323 | 156.950 | 55.906 | 68.398 |
| [680 ps](evidence/routed_tt680.json) | 1,832.5–2,042.5 | 1.66949 | 1.65863 | 0.06738 | 119.493 | 0.667 | 70.122 |
| [680 ps carry](evidence/routed_carry680.json) | 1,877.5–2,042.5 | 1.66942 | 1.65401 | 0.05557 | 119.617 | 22.417 | 70.029 |

The distributed-wire model passes both bursts at 640 ps. All 320
partial products beat the first previous receiver on each burst. On
the carry test, `n216` clears the minimum peak by just 5.93 mV.
The [flat Magic extraction](../rc_crosscheck/tt640/folded_flat.json)
fails at this period. Pair 92 resets to only 0.21733 V against a
0.18 V limit, eight assist pins miss their peak threshold, and
1,900 ps falls outside the common Q band.

At 680 ps the TX lead remains positive, but the smallest product lead
of 0.667 ps in the standard burst falls below the 5 ps maximum timestep.
The [2 ps repeat](evidence/refine_tt680.json) passes with 119.024 ps
of TX lead and 0.253 ps of product lead. Treat the product and receiver
edges as a near tie in both runs.
For both bursts, setup at the transmitter pins exceeds 107 ps and hold
exceeds 158 ps. Bit 8 sets the opening of the joint Q window on the
carry burst. Bit 0 sets its closing. The 1,960 ps read leaves 82.5 ps
on each side across both bursts in this model.

At the [fast corner](../routed_pvt/folded_dot_ff.json), the dot passes
at 460 ps with a 1,250 ±20 ps read after 1.5 ns of power-up and settling.
The full power-on trace includes two data rails crossing half supply
before that interval ends. At the [slow corner](../routed_pvt/folded_dot_ss.json),
2,160 ps spacing fails to establish a common Q band. A [longer high
clock phase](../routed_pvt/folded_dot_duty.json) also fails.

## Folded devices on the original wires

At TT (1.8 V, 25 °C) both six-word tests pass at 640 ps with
the original [pad-free wiring](../padfree/dot4_padfree.json). OpenRCX
skipped one loop on `xrx4/clear`. All ten clear inputs remain connected.

| Wire and device choice | Common Q band (ps) | Minimum assist (V) | Maximum data trough (V) | Minimum TX lead (ps) | Minimum product lead (ps) | Energy per launch (pJ) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Tight, original](../padfree/evidence/routed_tt640.json) | 1,787.5–1,962.5 | 1.72440 | 0.02446 | 120.675 | −5.532 | 67.784 |
| [Folded, original](evidence/preview_tt640.json) | 1,807.5–1,967.5 | 1.67908 | 0.04367 | 123.793 | −0.669 | 68.119 |
| [Folded carry stress, original](evidence/preview_carry640.json) | 1,842.5–1,967.5 | 1.69122 | 0.04367 | 127.579 | 18.052 | 68.163 |

On the standard burst, 319 of the 320 partial products in the five
handoffs rise before the first previous receiver input. The remaining
0.669 ps difference is below the maximum 5 ps timestep. All 320 products
beat the last previous receiver. On the carry stress all 320 beat even
the first receiver. In both bursts, at least 71 old arithmetic outputs
remain high throughout each new TX rise spread.

The [600 ps preview](evidence/preview_tt600.json) gets every Q bit right
at 1,900 ±20 ps and all 320 products beat the first receiver. It fails
the assist check at 16 pins. The weakest, `f116`, peaks at 1.5903 V
against the 1.62 V requirement.

## Electrical checks

The standard and carry bursts use six launches with no bubbles.
At TT the 640 ps test requires all ten stored bits to be valid
1,900, 1,920 and 1,940 ps
after each launch. All three times must lie in one common sampled
10%/90% voltage window. The standard result sequence is 0, 900, 123,
552, 471, 471. The carry stress uses 0, 900, 511, 512, 511, 512 to
toggle all ten result bits together.

The separate [eight-word challenge](../rc_crosscheck/challenge.py)
uses disjoint operands and a fixed 2,000 ±20 ps read at TT with
680 ps spacing. In a 2×2 tile, row 0 and column 0 repeat the dot
challenge. Row 1 and column 1 start three words later and wrap around.
Use `--challenge --period 680 --read 2000` for this sequence.

The [pulse checks](../compact_rc/dot.py) cover 306 output pairs, 534
logic input pairs, ten receiver input pairs, 274 assist pins and twelve
timing taps. Each handoff requires every new TX pulse to start before
any previous word reaches a receiver. At least one old arithmetic
output must stay high throughout those TX rises. Both comparisons use
half-supply crossings. Partial-product lead is reported separately.
Supply energy includes startup and drain, divided by the launch count.
The input sources, external registers and their power are outside the
simulated circuit. Only the initial reset is exercised.

## Cell area

The 242 replacements save 1,866.7904 µm², or 14.53% of the entire
dot. The 54 majority cells and 54 three-input XORs account for
1,486.4256 µm² of that saving. Their extracted internal capacitance
incident on the `fast` pin increases. Across all 242 cells it rises
from 383.25 to 483.61 fF.

Using the [registered boundary area](../area/COMPACT.md#local-tx2), four
10,978.0288 µm² dots plus 5,014.8096 µm² of storage, drivers and clock
cells would occupy **48,926.9248 µm²**. At 680 ps that leaves
3,110.4832 µm² below the [Pipe8 budget](../area/powered.json). This
projection compares occupied cell area times launch period at equal
work per tile. It assumes the same boundary and launch rate still work
after connecting all four dots. The held-input simulation cannot
establish registered throughput.

## Reproduce the tests

From `wave-physical`, prepare the [folded route](../compact_route/README.md#route-the-folded-dot-without-padding-capacitors)
and ngspice models first. Use a fresh scratch directory.

```sh
scratch=$(mktemp -d)
route=build/surfing/compact_route/dot4_folded
python3 -B surfing/folded_rc/run.py "$scratch/routed_tt640" --route "$route"
python3 -B surfing/folded_rc/run.py "$scratch/routed_carry640" --route "$route" --stress
python3 -B surfing/folded_rc/run.py "$scratch/routed_tt680" --route "$route" --period 680 --read 1960 --alternate 1950
python3 -B surfing/folded_rc/run.py "$scratch/routed_carry680" --route "$route" --period 680 --read 1960 --alternate 1950 --stress
python3 -B surfing/folded_rc/run.py "$scratch/refine_tt680" --route "$route" --period 680 --read 1960 --alternate 1950 --step 2
```

For the preview, prepare the [original pad-free
route](../padfree/README.md#repeat-the-comparison). The last SPICE
command intentionally reproduces a failed assist check.

```sh
python3 -B surfing/folded_rc/run.py "$scratch/preview_tt640" --preview
python3 -B surfing/folded_rc/run.py "$scratch/preview_carry640" --preview --stress
python3 -B surfing/folded_rc/run.py "$scratch/preview_tt600" --preview --period 600 --read 1900
python3 -B -m unittest discover -s surfing/folded_rc
```

Each run writes `run.log`, `trace.raw`, `results.json` and `summary.json`.
A failed burst returns 1. Repeat with `--measure-only` in the same output
directory to check the saved deck and measure the waveform again.
