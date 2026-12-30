# Widen the buffer and XOR pulses

Use [`wsbuf` and `wsxor`](width.spice) to keep a data rail high longer
when the other input of the next gate can arrive late. Include
[the device wrappers](../../and.spice), [the original gates](../dual.spice)
and then `width.spice`. Changing an instance from `sbuf` to `wsbuf` or
from `sxor` to `wsxor` keeps the pin order and the number of transistors.

Both gates have one reset chain per rail. When the output rises,
`r2` falls and a narrow PMOS charges `r3`. That node now drives
the larger input capacitance of the next inverter. This delays the
falling edge of `pre`, which turns on the reset PMOS. Only these widths change.

| Reset transistor | Original (µm) | Wider pulse (µm) |
| --- | ---: | ---: |
| Third inverter PMOS | 1.10 | 0.42 |
| Fourth inverter NMOS | 0.55 | 1.25 |
| Fourth inverter PMOS | 1.10 | 2.50 |

Each data rail still drives 3 µm of evaluation NMOS. Each `fast` pin
still drives two 0.8 µm NMOS and two 0.42 µm PMOS. The output inverter
and its first feedback load stay fixed. Matching input widths does
not guarantee equal switching capacitance or delay. The
[extracted buffer](../../drive/wsbuf.json) and
[extracted XOR](../../drive/wsxor.json) fit the original 80.0768 and
90.0864 µm² footprints, respectively.

## Exercise the tile paths

The [fixture](fixture.json) uses the 14-level
[fanout tile](../../../../wave-array/surfing/OPTIMIZED.md) with 1.15 µm
timing inverters after the first two pairs. Its 17 connected gates span
levels 10–14. Buffer 1604 receives a real buffer output and drives
both XOR 1648 and majority 1649. The latter receives the outputs of
1603, 1604 and 1602. On input `0x00007fc300003a13` these carry
`100`. The two low-valued operands must overlap on their false rails.
The circuit retains every load of each of the 17 gates. Three
[receivers](../../io/io.spice) store bits 7, 8 and 9 of the first dot
product from gates 1751, 1740 and 1752.

Six input pairs use piecewise-linear voltage sources driven by the
[timing replay](../../../../wave-eda/surfing/bounds/README.md). Data
ramps use the [corner durations](../README.md#read-the-measurements).
The five timing inputs use recorded timing-tree leaf rise times and
pulse widths, with linear ramps matching the 20–80% slew. The last
measured timing waveform repeats when needed. Each internal data rail
has 1 fF of added capacitance. Each receiver input has 3 fF and each
stored output has 6 fF.

`base` uses the original gates. `selected` changes seven buffers
(1603, 1604, 1651, 1652, 1699, 1751, 1752) and three XORs (1648,
1697, 1740), the intersection of the
[selected driver list](../../../../wave-eda/surfing/bounds/results.json)
with this circuit. Boundary sources stay fixed between versions,
including gate 1552, which also appears on that list. `wide` leaves
1699 original to separate the effect of changing that load on 1649.

## Compare pulse widths and recovery

The eight-launch sequence is `0, W, 0, W, F, 0, W, 0`, where `W` is
the word above and `F` has all 64 bits high. The replay scales data
delays and pulse widths on opposing paths by 0.95 and 1.05. Only its
six input waveforms carry those perturbations into SPICE. All simulated
gates use the same device corner. The base circuit passes this sequence
even where the replay reports an overlap warning.

| Corner | Period (ps) | Base overlap at 1649 (ps) | Nine changes (ps) | Smallest width gain on those nine |
| --- | ---: | ---: | ---: | ---: |
| TT, 1.80 V, 25 °C | 850 | 90.290 | 147.237 | 32.71% |
| FF, 1.95 V, −40 °C | 600 | 51.370 | 86.569 | 31.29% |
| SS, 1.40 V, −40 °C | 2600 | 257.928 | 529.860 | 47.08% |

Overlap here uses the first `W` launch. The minimum gain compares
every modified gate and launch against its corresponding base pulse.
Changing 1699 as well gives the following ranges for the ten gates.
The last column is the largest ratio of additional recovery time to
additional pulse width for the same gate and launch.

| Corner | Width gain | Maximum absolute rise shift (ps) | Maximum recovery ratio |
| --- | ---: | ---: | ---: |
| TT | 27.08–38.21% | 1.120 | 0.890 |
| FF | 23.40–39.68% | 0.713 | 0.850 |
| SS | 39.76–57.71% | 11.053 | 0.897 |

The smallest gain occurs at 1699 in all three corners. At SS, a
rising edge at 1699 moves by 11.053 ps, and one unchanged gate takes
203.761 ps longer to recover. A timing model that only stretches
high intervals omits those effects.

## Stress the late operand

In the `skew_` runs, delay the two input waveforms of AND 1602 together
on the three `W` launches. The first shift approximates the difference
between the original overlap and the replay prediction. The last two
stress the circuit beyond that prediction. These imposed delays
measure sensitivity to skew. They do not calibrate on-chip variation.

| Corner | Extra delays (ps) | Base overlap at 1649 (ps) | Base peak at 1649, fraction of supply |
| --- | --- | --- | --- |
| TT | 19, 45, 95 | 77.565, 55.559, 7.384 | 1.029, 0.938, 0.162 |
| FF | 9, 25, 55 | 45.553, 33.511, 5.552 | 1.008, 0.887, 0.156 |
| SS | 88, 180, 265 | 168.207, 77.339, −7.598 | 0.682, 0.172, 0.161 |

At SS the 88 ps shift weakens the majority pulse enough that 1699
and 1740 miss it. The receiver already holds the requested zero, so
the stored bit alone hides the failure. With the larger two shifts
the separate XOR 1696 also misses its pulse. Receiver 1751 then holds
zero instead of one. Widening all ten selected gates restores both
bits and all internal events on these eight SS launches. At TT and
FF the base circuit stores the correct values despite missing
internal pulses.
The ten changes restore all 408 gate events and 72 reads across the
three skewed runs.

| Corner | Overlap at 1649 after ten changes (ps) | Lowest active peak in slice | Least reset headroom (ps) |
| --- | --- | ---: | ---: |
| TT | 134.883, 112.527, 60.952 | 0.99954 | 232.690 |
| FF | 80.773, 68.315, 38.265 | 0.97207 | 205.104 |
| SS | 440.848, 346.713, 258.314 | 1.00849 | 404.165 |

## Vary only gates upstream of the slice

At SS, shorten the period to 2450 ps and launch `0, W, F, W, 0`.
First-dot bit 8 should read `0, 0, 1, 0, 0`. The
[three replay cases](../../../../wave-eda/surfing/bounds/reduced.py)
use identical timing sources at every simulated gate. They differ
only in the six incoming pulse pairs. `nominal` leaves the upstream
model unchanged. `seven` varies seven upstream sites. `strong` varies
opposing paths outside the 17 gates. The deviations are ±5% in
modeled data delays and widths, with the same sign applied to 5% of
each affected gate's minimum assist insertion. No manual skew is
added. Independent timing shifts need not arise together on a
physical clock tree. The [fit](../../../../wave-eda/surfing/bounds/README.md#reproduce-a-failure)
also limits its correction for large input skew.

In `strong`, the schematic majority 1649 sees 123.628 and 127.585 ps
of overlap on the two `W` launches. Its false output reaches only
31.85% and 27.69% of supply. Both pulses disappear, so 1699 and
1740 also fail. The first miss leaves bit 8 at the expected zero.
The second holds the one from `F`, an incorrect stored result.
The lighter `seven` case gives the original schematic 232.432 and
235.852 ps of overlap. It passes despite the model's 4.08 ps
overlap warning.

**Changing buffer 1604 alone restores all 85 gate events and all
15 receiver reads in the strong schematic case.** Both changes below
leave the original timing pulses and the receiver schedule intact.

| Schematic in `strong` | First and second overlap (ps) | Least reset headroom (ps) | Five-launch energy (pJ) |
| --- | --- | ---: | ---: |
| `single`, only 1604 | 394.207, 396.629 | 536.305 | 12.951 |
| `selected`, ten gates | 395.277, 397.001 | 465.638 | 13.345 |

The single change needs less energy and leaves 70.667 ps more reset
headroom for these five words. This comparison does not cover the
other tile paths that motivated the larger driver list.

### Include cell capacitances

The `extracted_` runs replace every data gate and receiver with its
[layout view](../../layout/README.md#connect-the-extracted-views),
including [the wider buffer](../../drive/wsbuf.spice) and
[the wider XOR](../../drive/wsxor.spice) where selected. The links
still use the same 1 fF and 3 fF estimates. The upstream replay also
stays fixed. This isolates changes within the slice.

Without upstream perturbations, 1649 has 378.311 ps of overlap on
the first `W` in the schematic and 650.226 ps in the original extracted
cells. The receivers pass both runs. The read margin drops from
376.755 to 9.886 ps with cell extraction. The latter is smaller than
the 10.871 ps maximum integration step. Changing only the seven
upstream sites moves the earliest common read to 66.211 ps after
the scheduled sample.

With nominal inputs and ten changes, one original receiver narrowly
misses the read check. The two samples around the read of 1751 on
launch 1 are 0.89821 and 0.91944 of supply. Linear interpolation at
the requested instant gives 0.91752. This counts as a failed voltage
guard. It does not establish a wrong bit.

The original extracted cells in `strong` already have 449.253 and
452.603 ps of overlap. Every gate pulse arrives, but three of the
15 reads fall in a receiver transition. Both the original and the ten
modified gates need at least another 123.826 ps in the sampled traces
for all outputs to be valid together. The ten changes extend the
overlaps to 713.516 and 713.277 ps and introduce six reset warnings.
The largest overruns the conservative guard by 92.423 ps. Even the
closest reset still precedes the next trigger by 640.962 ps.

In the `_sense2` variants, all three receivers use the
[alternate extracted input inverters](../../layout/sense2.spice).
Each uses a 1.20 µm NMOS and a 0.45 µm PMOS, preserving their combined
gate width. With `strong` inputs, the faster receiver corrects one
of the three late reads. The earliest common read moves to 58.600 ps
after the scheduled sample. The table compares the same five words
and the same external loads. A negative reset headroom means a
guard miss, even if the next pulse still passes.

| Data changes in `strong` | Receiver | Late reads at two periods | Least reset headroom (ps) | Five-launch energy (pJ) |
| --- | --- | ---: | ---: | ---: |
| None | Original | 3 | 106.202 | 15.998 |
| Only 1604 | Original | 3 | 100.950 | 16.029 |
| Ten gates | Original | 3 | −92.423 | 16.436 |
| None | `sense2` | 2 | 106.202 | 16.011 |
| Only 1604 | `sense2` | 2 | 100.950 | 16.042 |
| Ten gates | `sense2` | 2 | −103.294 | 16.451 |

The following offsets give the first sample of the common valid
read interval measured from two periods. Negative values leave time
before the scheduled read. Every interval extends to the upper limit
of the scan, 1225 ps. In all three input cases the original data cells
and `sense2` have valid reads at a 60 ps offset, with no reset warnings.
That offset leaves only 1.4 ps beyond the start of the valid interval
in `strong`. The original receiver needs a 124 ps offset on this same
grid. The tests omit the remaining tile outputs and routed wire delays.

| Extracted cells and receiver | Nominal (ps) | Seven sites (ps) | Strong (ps) |
| --- | ---: | ---: | ---: |
| Original data and receiver | −9.886 | 66.211 | 123.826 |
| Ten changes and original receiver | 0.985 | 66.211 | 123.826 |
| Original data and `sense2` | −75.112 | 0.985 | 58.600 |
| Ten changes and `sense2` | −64.241 | 0.985 | 58.600 |

## Read the measurements

[Each row](samples.csv) covers one gate on one zero-based launch.
For receiver rows a blank `stored` means the two samples did not
both fall in one valid voltage band. Other gates have no storage.
`rise_ps` is relative to the corresponding root edge. Width and overlap
use half-supply crossings. A negative overlap means the first pulse
ended before the other arrived. `peak` and `quiet` are the maximum
expected and opposite rail voltages divided by supply. The expected
rail must pulse once, reach 90% and return low. The opposite rail
must stay below half supply. A missing pulse leaves its timing fields
empty. The next pulse remains associated with its own launch.

Recovery starts at the last required input edge and includes one
maximum timestep beyond the final excursion of either output or
`r3` above 10% or either dynamic node, `r2` or `pre` below 90%.
`ready_ps` measures remaining time to the next timing edge minus a
quarter period. The final launch uses one additional period from
the last edge. A reset warning records a missed guard. The measurement
continues past the guard to find the first settled sample and reports
the margin to the next actual enabling input, where available.

The receiver must match the arithmetic result within 10% of supply at
both samples bracketing the root edge plus two periods. In parallel,
`aperture.common_ps` intersects the valid intervals of every receiver
and launch for offsets up to half a period on either side of that read.
Only intervals bracketed by valid samples count. This diagnostic preserves
the original read failures. The intervals describe these waveforms,
without external register setup, hold or clock jitter.

The [report](results.json) covers 36 ngspice 45.2 transients, 3,825
gate events and 675 receiver reads, including failures. It retains
deck, model and trace hashes.
For runs saving `i(vdd)`, it also gives initial current with clear
asserted, signed mean supply current in the final 5% of one period
and supply energy over the entire transient. Residual charging can
affect the tail. These currents do not bound static leakage. The
energy excludes ideal input and timing drivers.

## Reproduce

From `wave-physical`, use Python 3.10 or newer for the offline checks.

```sh
python3 -B -m unittest discover -s surfing/cells/width
```

With the sibling `wave-array` and `wave-eda` repositories present,
regenerate the fixture, then run the ngspice tests serially. The
[model setup](../../README.md#reproduce) pins the SKY130 revision.
The decks, logs and raw traces remain under `build/surfing/width`.

```sh
p=surfing/cells/width
b=build/surfing/width
python3 -B "$p/fixture.py"
cmp "$p/fixture.json" "$b/fixture.json"
nice -n 12 python3 -B "$p/run.py"
python3 -B "$p/collect.py"
cmp "$p/samples.csv" "$b/samples.csv"
cmp "$p/results.json" "$b/results.json"
```
