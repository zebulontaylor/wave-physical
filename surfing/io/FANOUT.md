# Drive the first product gates without a copy tree

[The two transmitters](fanout.spice) share a data inverter and two NANDs
across multiple output inverters. Each `tN fN` pair drives two
[dual-rail ANDs](../cells/dual.spice). The input bit must stay stable
through the launch pulse, as in the [single-output interface](README.md).
Include `and.spice`, `io/io.spice` and `io/fanout.spice` from `surfing/`.
Use one transmitter per held input bit.

```spice
Xdot d launch t0 f0 t1 f1 vdd surf_tx2
Xtile d launch t0 f0 t1 f1 t2 f2 t3 f3 vdd surf_tx4
```

The [dot product and tile graphs](../../../wave-array/surfing/optimized.py)
use two and four copies per bit respectively. The original transmitter
fans out to two buffers. For the tile, those buffers each drive two more
buffers. The table uses [transmitter](../layout/alternate.lef),
[original interface](../layout/support.lef) and [buffer](../layout/cells.lef)
cell footprints. It excludes the timing network and placement space.

| Input bank | Original cells per bit | Area per bit (µm²) | Shared cell | Area per bit (µm²) | Saving across bank (µm²) |
| --- | --- | ---: | --- | ---: | ---: |
| 32-bit dot product | `surf_tx` + 2 `sbuf` | 205.20 | `surf_tx2` | 62.56 | 4564 |
| 64-bit tile | `surf_tx` + 6 `sbuf` | 525.50 | `surf_tx4` | 80.08 | 28,507 |

## Load one launch leaf

[The bench](fanout.py) applies four held bits to one fully populated
leaf of a [64-slot timing tree](../tree/tree.py). The launch tap drives
four transmitters through a branch inverter, 25 µm of met4, a leaf
inverter and 10 µm of met2 per pin. Unused leaf slots have capacitive
loads. The copy and AND stages each have their own tree driven by
successive taps of the same clock-derived [timing chain](../pulses/chain.py).

The lower two input bits and upper two input bits form all four pairs
of operands. Each copy computes all four ANDs, so each transmitter
or last buffer output drives two real gate inputs plus 1 fF per rail.
One AND has 6 fF per output rail and the others have 12 fF. The six
launches are `0, 15, 15, 3, 12, 5`. Data changes one fifth of a period
before each rising root edge. A valid trial requires the right pulse
sequence on both rails of every gate and transmitter, 90% peaks and
reset before the next event. Input overlap is the earlier fall minus
the later rise at half supply. Recovery margin measures the interval
from both outputs below 10% and both dynamic nodes and reset gates
above 90% until the first input of the next operation.

[The nominal measurements](fanout.json) use 0.95 µm NMOS widths in the
delay pairs and a short launch tap. Each row reports the delay from
the local launch pin to the AND inputs and their pulse widths in ps.
The [three process, voltage and temperature settings](README.md#check-the-capture-time)
match the single-transmitter test.

| Corner | Period | Two-copy delay | Width | Four-copy delay | Width |
| --- | ---: | ---: | ---: | ---: | ---: |
| TT | 1000 | 83–85 | 168–172 | 102–106 | 172–177 |
| FF | 700 | 49–51 | 108–112 | 62–65 | 112–118 |
| SS | 3000 | 253–257 | 716–725 | 305–311 | 783–793 |

Each JSON row also records charge drawn from the root and each
transmitter launch pin per operation. The calculation integrates only
the positive charging current. `supply_pj` integrates signed current from
the bench supply over the whole transient, multiplies by supply voltage
and divides by six. It includes all padding, idle time and the short
clock chain, and excludes energy supplied directly by external sources.
It is specific to this four-bit bench.

## Compare drive and charge

At TT and 1,000 ps, [the copy trees](comparison.json) and shared
transmitters drive the same AND loads through 1 fF rail wires. Each
case uses a single root. Delays and overlaps are in ps. Charge per operation
is in fC and supply energy in pJ.

| Outputs per bit | Path | Root to AND | Minimum input overlap | Root charge | Launch charge per bit | Supply energy |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 2 | Two buffers | 402–427 | 155.0 | 14.275 | 9.80–9.85 | 8.246 |
| 2 | Shared transmitter | 342–364 | 166.2 | 14.259 | 9.65–9.68 | 5.299 |
| 4 | Six buffers | 477–503 | 151.0 | 14.285 | 9.80–9.85 | 14.577 |
| 4 | Shared transmitter | 363–385 | 168.8 | 14.259 | 9.44–9.47 | 7.394 |

The shorter chain removes timing trees as well as data buffers. The
change in total energy includes both. Sharing does not quadruple the
launch input capacitance because only the output inverters are copied.

With the same 1 fF wires at TT, both four-output paths pass the
550 ps interval. Minimum recovery margins are 178.809 ps for the
shared transmitter and 163.829 ps for the two buffer levels. Both
fail at 350 ps. The first failing check is a weak transmitter pulse
in the shared path and a data change during launch in the copy tree.

## Match the timing profiles

The longer timing benchmarks use 15 taps and a 64-slot branch network
at each tap. The first two inverter pairs use 0.8 µm NMOS devices.
Widths below are in ps for the pulse at the first AND input. Each row
uses six launches through four transmitters. The other thirteen taps
carry branch loads and a 3 fF probe in one slot per tree. These tests
exercise the launch and the first AND level. Check later levels and
the [receiver](APERTURE.md) separately before setting a word rate.

| Later pairs (µm) | Corner and period (ps) | Two outputs per bit | Four outputs per bit |
| ---: | --- | ---: | ---: |
| [0.95](tapered.json) | TT 850 | 184–189 | 193–200 |
| 0.95 | FF 600 | 120–124 | 127–133 |
| 0.95 | SS 2600 | 733–742 | 801–812 |
| [1.15](accelerated.json) | TT 800 | 184–189 | 193–200 |
| 1.15 | FF 550 | 120–124 | 127–133 |
| 1.15 | SS 2300 | 733–742 | 801–812 |
| [1.15](ss2450.json) | SS 2450 | 733–743 | 801–812 |

The 1.15 µm decks use the root phase, half-period and maximum step
of the [matched timing profiles](../pulses/cadence.json) and
[SS 2450 ps profile](../pulses/fanout_ss_2450_1_15.json).
[The fixed schedule](fixed.json) also measures four outputs per bit
at 850/600/2600 ps with the [same 1.15 µm width](../pulses/widths.json).
The minimum recovery margins in that order are 472.268, 357.223
and 1,281.202 ps. These are local to this bench.

## Check rail voltage after adding wire

The TT wire experiment replaces the 1 fF on one pair feeding the ANDs
with a met2 π model. It keeps the two actual AND loads at the far end.
The [wire constants](../tree/tree.py) are 0.8929 Ω/µm and 0.136233 fF/µm.
Only the last pair of wires changes, leaving earlier levels and other
bits at 1 fF. This creates skew as well as a slower edge.

At [140 µm](wire.json), 125.006 Ω and 19.073 fF per rail, the weakest
pulse from `surf_tx4` reaches only 62.74% of supply. All six pulses on
that pair fail the 90% threshold. All 96 AND results still have the
correct sequence and reach 97.86% or more. A logical check of just
those outputs would miss the poor drive.

The [wire sweep](comparison.json) uses 0.95 µm inverter pairs throughout
and a 1,000 ps period. The 40 µm case already exceeds the available
drive for `surf_tx4`. The two-level buffer tree passes through 140 µm
in this sweep. Values in the last two columns count rising half-supply
crossings across all AND outputs, with 96 expected.

| Wire length (µm) | Capacitance per rail (fF) | Shared transmitter | Two buffer levels | Shared rises | Tree rises |
| ---: | ---: | --- | --- | ---: | ---: |
| 40 | 5.45 | Weak pulse | Pass | 96 | 96 |
| 140 | 19.07 | Weak pulse | Pass | 96 | 96 |
| 440 | 59.94 | Missing pulse | Weak pulse | 84 | 90 |

The cell area savings require short, lightly loaded transmitter wires.
Check actual routes before removing the buffers.

## Check extracted cells

[The extracted comparison](margin.json) uses the
[Magic cell netlists](../layout/README.md) for the clock path,
transmitters and gates, plus the same lumped wires. At TT 1,000 ps,
with 0.95 µm inverter pairs, the launch pin stays high for
158.4–159.1 ps. Twenty of 96 TX4 pulses fail to reach 90% of supply.
The lowest reaches 89.18%. Changing just the first two pairs to
0.8 µm widens the launch to 178.2–178.6 ps. The lowest TX4 pulse
reaches 95.00% and all 96 AND results pass. Both runs use a 5 ps
maximum step and 1 fF rail wires. This does not establish a wire
budget for a placed network.

## Reproduce

Run from `wave-physical` with [ngspice and the pinned SKY130 models](../README.md#reproduce).
The studies reuse transient paths under `build/surfing/io/fanout/`.
Run them sequentially. Each summary retains the deck and source hashes.

```sh
python3 -B surfing/io/fanout.py fanout
python3 -B surfing/io/fanout.py comparison
python3 -B surfing/io/fanout.py tapered
python3 -B surfing/io/accelerated.py
python3 -B surfing/io/accelerated.py --ss2450
python3 -B surfing/io/fixed.py
python3 -B surfing/io/margin.py
python3 -B surfing/io/wire.py
for study in fanout comparison tapered accelerated ss2450 fixed margin wire
do
    cmp "surfing/io/$study.json" "build/surfing/io/fanout/$study.json" || exit 1
done
```
