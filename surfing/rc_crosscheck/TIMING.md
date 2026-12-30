# Test sensitivity to extraction on two routed dots

## Folded arithmetic

The fixed 2,000 ps read chosen on two input sequences also gives
the correct sums for [eight new words](#independent-operands).
Both extractions still fail an internal pulse-height check at 680 ps.
Check pulse amplitude at every logic pair even when all stored results
pass their sampling guards.

At 680 ps launch spacing, the original and carry sequences share a
**1,952.5–2,042.5 ps** sampled read window across both extractions.
The original 1,960 ps read passes at its center, but its early guard
fails on the flat carry trace. A [scan of those four recordings](tt680/shared.json)
finds five centers on the 10 ps grid with valid reads at the center
and 20 ps before and after it. Of these, 2,000 ps leaves the most room,
22.5 ps to the nearer window edge after the guard.

![Common Q bands, reset and peak extrema at the original fixed reads](bands.svg)

### Original sequence

At **680 ps**, the folded dot passes the same six launches in
[distributed RC](../folded_rc/evidence/routed_tt680.json) and
[flat Magic](tt680/folded_flat.json). The common 10/90% read window
across models is 1,902.5–2,042.5 ps. Both models pass the 1,960 ps
read and its ±20 ps checks. A second center at 1,950 ps also passes.
Bit 8 sets the opening and bit 0 sets the closing. At 1,960 ps, the
earliest guarded read sits 37.5 ps after the latest opening.

| Folded dot at 680 ps | Distributed RC | Flat Magic C only |
| --- | ---: | ---: |
| Common 10/90% Q band after launch (ps) | 1,832.5–2,042.5 | 1,902.5–2,107.5 |
| Minimum D setup / hold (ps) | 107.10 / 158.13 | 111.87 / 131.43 |
| Minimum TX / product lead (ps) | 119.49 / 0.67 | 155.52 / 38.68 |
| Weakest TX peak / worst reset (V) | 1.82819 / 0.00291 | 1.82799 / 0.00272 |
| Weakest data peak / worst reset (V) | 1.65863 / 0.06738 | 1.65237 / 0.13600 |
| Weakest timing peak / worst reset (V) | 1.66949 / −0.00440 | 1.67177 / 0.00178 |
| Energy per launch (pJ) | 70.122 | 72.057 |

The smallest distributed product lead is shorter than one 5 ps
simulation step. The TX lead and simultaneous arithmetic activity
establish overlap separately.

### Carry boundary

The [distributed](../folded_rc/evidence/routed_carry680.json) and
[flat](tt680/folded_carry_flat.json) carry tests use the same waveforms
except for the 32 data inputs. The six expected sums are 0, 900, 511,
512, 511 and 512. All pulse, input stability and overlap checks pass.
On the flat trace, `q8` is unsettled at the fifth early read, 1,940 ps
after launch. The alternate center at 1,950 ps also fails. Both
original results stay in the evidence.

| Carry at 680 ps | Distributed RC | Flat Magic C only |
| --- | ---: | ---: |
| Common 10/90% Q band after launch (ps) | 1,877.5–2,042.5 | 1,952.5–2,107.5 |
| Minimum D setup / hold (ps) | 110.90 / 158.13 | 115.60 / 131.43 |
| Minimum TX / product lead (ps) | 119.62 / 22.42 | 159.72 / 50.75 |
| Weakest data peak / worst reset (V) | 1.65401 / 0.05557 | 1.67262 / 0.08831 |
| Weakest timing peak / worst reset (V) | 1.66942 / −0.00232 | 1.67474 / 0.00178 |
| Energy per launch (pJ) | 70.029 | 72.001 |

The [phase scan](shared.py) intersects all four sampled windows and
checks each eligible center against the original traces. It rejects
any non-read failures before accepting a shared center.

### Independent operands

The [independent test](tt680/protocol.json) fixes the launch spacing at
680 ps and checks reads 1,980, 2,000 and 2,020 ps after each launch.
The [generator](challenge.py) draws eight new words with 16 distinct
16-bit operands, excluding the operands in the original and carry tests.
It selects four words for transitions across 511 and 512 in both
directions and leaves the other four sums unconstrained. All 32 input
bits change at least once. The expected sums are 272, 511, 512, 220,
125, 512, 511 and 200.

| Eight words at 680 ps | [Distributed RC](tt680/challenge_distributed.json) | [Flat Magic C only](tt680/challenge_flat.json) |
| --- | ---: | ---: |
| Common 10/90% Q band after launch (ps) | 1,887.5–2,042.5 | 1,952.5–2,102.5 |
| Bad bits at 1,980 / 2,000 / 2,020 ps | 0 / 0 / 0 | 0 / 0 / 0 |
| Minimum D setup / hold (ps) | 108.81 / 157.98 | 113.70 / 132.31 |
| Minimum TX / product lead (ps) | 116.62 / 2.70 | 155.14 / 37.38 |
| Weakest data peak / worst reset (V) | 1.60277 / 0.07306 | 1.61066 / 0.13524 |
| Weakest timing peak / worst reset (V) | 1.66601 / −0.00109 | 1.67122 / −0.00017 |
| Energy per launch (pJ) | 70.523 | 72.458 |

The seventh input changes the result from 512 to 511. In both models
the false output of XOR gate 216 falls short of 1.62 V. Both sinks
(`xg233:bf` and `xg234:bf`) also fail. In distributed RC the signal
rises through 0.90 V at 5,245.9 ps, only 68.7 ps before its assist
falls through the same threshold. The load on `n216` is 37.75 fF
composed and 39.97 fF flat. The signal, coupling and input timing
all affect peak voltage. A capacitance threshold alone cannot decide
whether a pulse will pass.

### Where the 640 ps checks differ

The [routed folded dot](../folded_rc/evidence/routed_tt640.json)
passes TT at 640 ps with distributed OpenRCX and the isolated folded
cells. The [flat transient](tt640/folded_flat.json) of the
[same layout](../assembly/folded_export.json) misses three checks.

| Folded dot at 640 ps | Distributed RC | Flat Magic C only |
| --- | ---: | ---: |
| Common 10/90% Q band after launch (ps) | 1,832.5–2,002.5 | 1,902.5–2,067.5 |
| Bad bits at 1,900 / 1,920 / 1,940 ps | 0 / 0 / 0 | 1 / 0 / 0 |
| Minimum D setup / hold (ps) | 107.41 / 120.67 | 111.62 / 96.61 |
| Minimum TX / product lead (ps) | 155.70 / 32.98 | 195.12 / 75.02 |
| Weakest TX peak / worst reset (V) | 1.82884 / 0.00369 | 1.83033 / 0.00354 |
| Weakest data peak / worst reset (V) | 1.63103 / 0.09662 | 1.62050 / 0.21733 |
| Weakest timing peak / worst reset (V) | 1.64276 / 0.00094 | 1.61937 / 0.01473 |

* `q8` is unsettled at the earliest guarded read of the fifth word.
  A 1,940 ps center gives correct reads at all three delays in the flat run.
* Pair 92 never falls below 0.18 V between the third and fourth launches
  of that pair. The driver and two sinks all flag the same voltage.
* The last `p0_2_l1` pulse misses 1.62 V by 0.63 mV. Eight assist pins,
  including `f153`, share this branch. The weakest arithmetic pulse
  (`n216`) clears 1.62 V by 0.50 mV. Treat both sub-millivolt differences
  as marginal with a 5 ps timestep.

Retiming a read cannot fix the two internal pulse problems. The [capacitance
inventory](folded.json) matches all 4,968 MOS cards including junction
areas and perimeters. It finds 41.22 fF composed and 44.42 fF flat
on `n92`. Coupling to other graph signals changes from 17.15 to
31.89 fF. The assist branch changes from 57.44 to 61.42 fF.
The assembled model includes all 38,250 nonzero capacitors directly.
Both the capacitance model and wire resistance change in this comparison.

## Packed Tight cells

The [134 µm route](../pack_rows/README.md#check-reset-between-launches)
fails at 640 ps with every extraction tested. The ten stored bits give
all six expected sums at 1,900, 1,920 and 1,940 ps. Pair 139 and its two
loads fail to reset in four of the five gaps. Fix the long `n139` route
before relying on the read window.

![Fourth gap of pair 139 and third assist pulse at f100](tt640/pulses.svg)

The left trace shows the higher of the two driver voltages. A valid reset
needs both below 0.18 V at the same sample. On the right, the third pulse
of `f100` peaks just 15 mV above 1.62 V in flat Magic. It spends about
28 ps above that threshold, compared with 74 ps using the composed
capacitances alone. Crossing times use linear interpolation. The 5 ps
maximum step limits the precision of short intervals.

### Compare the same six launches

| Measurement | [Distributed RC](tt640/distributed.json) | [Composed C only](tt640/composed.json) | [Flat Magic C only](tt640/flat.json) |
| --- | ---: | ---: | ---: |
| Common 10/90% Q band after launch (ps) | 1,792.5–2,002.5 | 1,792.5–2,002.5 | 1,867.5–2,062.5 |
| Minimum D setup / hold at launch (ps) | 106.54 / 121.50 | 106.75 / 123.48 | 111.66 / 98.39 |
| Minimum TX / product lead over prior receiver (ps) | 137.34 / 28.82 | 137.56 / 29.05 | 171.14 / 55.74 |
| Weakest TX peak / worst reset (V) | 1.83018 / 0.00282 | 1.83014 / 0.00281 | 1.82322 / 0.00172 |
| Weakest gate peak / worst reset (V) | 1.72157 / 0.36692 | 1.72150 / 0.37131 | 1.68105 / 0.51950 |
| Weakest gate input peak / worst reset (V) | 1.72094 / 0.36949 | 1.72150 / 0.37131 | 1.68105 / 0.51950 |
| Weakest timing peak / worst reset (V) | 1.69137 / 0.00021 | 1.69627 / −0.00064 | 1.63505 / 0.00408 |
| Time above 1.62 V at `f100`, pulse three (ps) | 72.18 | 74.24 | 27.94 |
| Time below 0.90 V on `n139`, gap four (ps) | 181.26 | 180.28 | 150.83 |

All 64 TX and 242 gate pairs, 534 logic input pairs, ten receiver pairs,
274 launch or assist pins and 12 taps have the expected pulse counts.
The leads compare the last new rise with the first prior result at a
receiver, at 50% supply. The common Q band intersects the sampled
10/90% intervals across all launches and bits. The three models agree
over 1,867.5–2,002.5 ps. That leaves 32.5 ps before the earliest guarded
read and 62.5 ps after the latest.

Removing the 2,138 wire resistors leaves the sampled Q band unchanged
and raises the worst driver trough by 4.4 mV. Changing extraction with
both wire networks shorted raises it another 148 mV and moves the Q band
75 ps later at opening and 60 ps later at closing. The fourth `n139`
fall moves 40.7 ps later and the next rise only 11.3 ps later. The
resulting 29.5 ps loss of low time occurs even though [incident C](pack134.json)
on `n139` changes from 39.65 to 39.46 fF. Coupling to other graph signals
rises from 22.87 to 28.12 fF. The waveform depends on neighbouring
activity and the arrival times of the gate inputs and assist.

Use the reset and weak-pulse checks alongside Q when choosing a route.
The [distributed 700 ps result](../pack_rows/evidence/tt700.json) clears
the reset threshold by 23 mV. This comparison at 640 ps cannot certify
that margin at 700 ps or bound the error for other layouts.

### What's in each run

The [distributed reference](../pack_rows/evidence/tt640.json) combines
387 extracted cells with OpenRCX signal wires. The [builder](transient.py)
shorts each connected resistor network in the composed control and
retains all 2,821 wire capacitors to ground and 7,678 coupling devices.
The flat case includes [the assembled extraction](../assembly/pack134_export.json)
directly, with 4,968 matched MOS devices and 37,197 nonzero capacitors.
It adds no isolated cell or SPEF parasitics. All runs retain device
models, ten external 6 fF Q loads, ideal 1.8 V supplies, TT at 25 °C,
640 ps launch spacing, 30 ps ramps and a 70 ps D offset. None includes
package impedance or supply drop.

The two C-only runs save 759 net voltages and supply current. The
[checker](measure.py) maps each saved voltage to every pin on that
conductor. A driver and both its sinks can then flag the same physical
waveform. The distributed arm measures distinct endpoint voltages. The
difference between C-only runs includes the effects of extraction rules,
surrounding geometry and coupling across cell boundaries. Neither
extractor supplies a reference silicon measurement.

## Reproduce

From `wave-physical`, build the [packed route](../pack_rows/README.md)
and [flat include](../assembly/README.md#dots-without-capacitor-placeholders).
Use ngspice 45.2 and the SKY130 setup from the routed check.
The two C-only simulations run in sequence. The comparisons check deck,
include and sample hashes along with the measured values. The sample
hash covers the variable table and all binary values, excluding the
volatile ngspice header.

```sh
set -o pipefail
scratch=$(mktemp -d /dev/shm/flat-rc.XXXXXXXX)
nice -n 15 python3 -B surfing/rc_crosscheck/transient.py "$scratch"
for view in flat composed; do
    nice -n 15 python3 -B surfing/rc_crosscheck/measure.py "$scratch/pack134_$view" \
        --view "$view" | cmp - "surfing/rc_crosscheck/tt640/$view.json"
done
python3 -B -m unittest discover -s surfing/rc_crosscheck
```

For the [folded route](../folded_rc/README.md) and its [flat
export](../assembly/folded_export.json), use the same scratch parent.

```sh
nice -n 12 python3 -B surfing/rc_crosscheck/transient.py "$scratch" --top folded --view flat
nice -n 12 python3 -B surfing/rc_crosscheck/measure.py "$scratch/folded_flat" \
    --top folded --view flat | cmp - surfing/rc_crosscheck/tt640/folded_flat.json
nice -n 12 python3 -B surfing/rc_crosscheck/transient.py "$scratch" \
    --top folded --view flat --trial tt680
nice -n 12 python3 -B surfing/rc_crosscheck/measure.py "$scratch/folded_tt680_flat" \
    --top folded --view flat --trial tt680 | cmp - surfing/rc_crosscheck/tt680/folded_flat.json
nice -n 12 python3 -B surfing/rc_crosscheck/transient.py "$scratch" \
    --top folded --view flat --trial carry680
nice -n 12 python3 -B surfing/rc_crosscheck/measure.py "$scratch/folded_carry680_flat" \
    --top folded --view flat --trial carry680 | cmp - surfing/rc_crosscheck/tt680/folded_carry_flat.json
python3 -B surfing/rc_crosscheck/bands.py | cmp - surfing/rc_crosscheck/bands.svg
```

The scan also needs the original distributed 680 ps traces. To regenerate
those two traces in the same scratch parent, use the folded runner.

```sh
for trial in tt680 carry680; do
    extra=
    if [ "$trial" = carry680 ]; then extra=--stress; fi
    python3 -B surfing/folded_rc/run.py "$scratch/routed_$trial" \
        --route build/surfing/compact_route/dot4_folded --period 680 --read 1960 --alternate 1950 $extra
done
nice -n 12 python3 -B surfing/rc_crosscheck/shared.py "$scratch" "$scratch" \
    | cmp - surfing/rc_crosscheck/tt680/shared.json
```

Run the eight independent words with both extractions in sequence.
The [protocol](tt680/protocol.json) records the SHA-256 identifiers
of both input decks and the vector generator.

```sh
nice -n 15 python3 -B surfing/rc_crosscheck/transient.py "$scratch" --top folded --trial challenge
for view in distributed flat; do
    nice -n 15 python3 -B surfing/rc_crosscheck/measure.py "$scratch/challenge_$view" \
        --top folded --trial challenge --view "$view" \
        | cmp - "surfing/rc_crosscheck/tt680/challenge_$view.json"
done
```

To regenerate the distributed arm, the first command below exits 1 after
saving the expected reset failure. If its trace already exists, supply
that directory to the checker and plotter instead. Silent comparisons
mean the archived numbers and trace overlay match.

```sh
nice -n 15 python3 -B surfing/padfree/run.py "$scratch/tt640" \
    --route build/surfing/compact_route/dot4_pack134 --period 640 --read 1920
nice -n 15 python3 -B surfing/rc_crosscheck/measure.py "$scratch/tt640" \
    --view distributed | cmp - surfing/rc_crosscheck/tt640/distributed.json
python3 -B surfing/rc_crosscheck/plot.py "$scratch/tt640" "$scratch/pack134_composed" \
    "$scratch/pack134_flat" | cmp - surfing/rc_crosscheck/tt640/pulses.svg
```
