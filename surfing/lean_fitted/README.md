# Inset pulse width and recovery

The [extracted cells](../dense/inset.spice) see a different time budget
at each level of the 2×2 tile. A half-supply gap counts the time from
one pulse falling to the next pulse rising. The output can still be
discharging at the beginning of that gap, and the next input can arrive
before the next output rises.

## Where the gap goes

The [connected TT480 run](../lean/traces/cut2_inset_gds_tt_480_d70.json)
used one held-input update 70 ps after each root edge. Its 256 physical
transmitter pairs and 968 gates produced six pulses each. All figures in
this table use the five adjacent pairs per node. Width, gap and the
gap-to-width ratio have separate medians. The last column counts the
longest contiguous sampled interval with **both** rails below
10% in the tightest return at that level. Times are in ps.

| Level | Median width | Median gap | Median ratio | Minimum gap | Shortest low span |
| --- | ---: | ---: | ---: | ---: | ---: |
| TX4 | 193.336 | 286.311 | 1.481 | 281.927 | 235 |
| 1 | 270.349 | 211.005 | 0.772 | 192.870 | 135 |
| 2 | 281.840 | 198.475 | 0.697 | 152.502 | 95 |
| 3 | 282.974 | 197.887 | 0.695 | 120.599 | 70 |
| 5 | 272.700 | 212.091 | 0.776 | 131.503 | 75 |
| 10 | 313.587 | 170.369 | 0.545 | 139.762 | 80 |
| 11 | 249.780 | 255.453 | 0.988 | 142.155 | 95 |

The blank interval spans roughly 1½ pulse widths at the transmitters.
It shrinks as pulses widen in the arithmetic gates. For example, on
majority gate 779, the second word's active output rose at 1,189.751 ps
and fell at 1,536.927 ps. The next word rose at 1,657.526 ps.
The [saved input waveforms](gap_inputs.json) identify this pair as the
tightest of all 6,120 adjacent pairs. This particular connected run also
misses its [common receiver read](../lean/traces/cut2_inset_gds_tt_480_d70.json).
The internal pulse measurements and the output sampling test are separate.

## Replay the most closely spaced pair

The [cone experiment](gap.py) uses all 27 extracted cells from 779
through the five final receivers for output bits 25–29. It preserves
the tile's wire capacitances and receiver loads. The 15 incoming
dual-rail pairs and 27 timing leaves are piecewise-linear replays of the
original trace, quantized to 1 fs and 1 µV. Their upstream drivers and
the feedback of changed loads into those drivers are outside this test.

The nominal replay reproduces the 162 data arrivals to within 0.627 ps.
After the last old control fell through half supply on 779, both internal
drains returned above 90% in 102.421 ps. Most of that time elapsed
while the outgoing pulse was still high. The outputs both reached 10%
23.640 ps after the old output's half-supply fall. All four reset
conditions held simultaneously over a sampled span of 45 ps. The first
such sample preceded the next input by 26.369 ps and the second agreeing
majority input by 31.483 ps.

The [interval sweep](gap.json) moves the third launch and every later
launch earlier by the same amount. Time is removed inside each boundary
signal's measured low plateau, preserving the 10%, 50% and 90% edges.
Only the second-to-third spacing changes. All other launch intervals
remain 480 ps. Each replay uses a 2 ps maximum step.

| Spacing (ps) | Gap at 779 (ps) | Reset lead over first input (ps) | Reset lead over majority enable (ps) | Lowest simultaneous rail maximum (V) | Downstream result |
| ---: | ---: | ---: | ---: | ---: | --- |
| 480 | 120.691 | 26.369 | 31.483 | 0.008 | All pulses |
| 460 | 100.775 | 6.369 | 11.483 | 0.010 | All pulses |
| 440 | 80.986 | −13.631 | −8.517 | 0.014 | All pulses |
| 425 | 66.036 | None | None | 0.034 | All pulses |
| 415 | 55.741 | None | None | 0.095 | All pulses |
| 410 | 50.451 | None | None | 0.137 | Three pairs miss 10% return |
| 405 | 44.715 | None | None | 0.215 | Both rails fire at 1209 and 1221 |

The voltage column takes the lower envelope over time of the larger
output voltage. A value below 0.18 V establishes that both rails were
low at a sample. “None” means no sample with both rails low **and** both
drains charged at 779. The four reset conditions are a conservative
screen. At 415 ps the lower drain never exceeded 1.61857 V while the
other was charged, just below the 1.62 V screen. Every output pair still
sent the expected six full-swing pulses. At 405 ps, gates 1209 and 1221
each emitted seven pulses across the two rails. Their receiver transition
counts still matched, masking the extra events.

### Which pulse to change

At 405 ps, removing 20 ps from the high plateaus of the old data on
the three inputs to 779 raised its output gap from 44.715 to 61.649 ps.
Gate 1209 recovered, but 1221 still fired on both rails. Shortening the
27 old timing pulses by 20 ps instead gave only 46.414 ps at 779.
Both bad pairs remained, and receiver Q27 also lost its first high result.
The late data edges keep the pull-downs conducting after the assist ends.
Reducing those data tails is the more effective local adjustment here.

Widening the old timing pulses by 20 ps at the original 480 ps spacing
reduced the reset lead over majority enable to 28.083 ps. Widening them
by 90 ps left no simultaneous reset sample. These controls move the
local trailing edges with fixed leading edges. A change in root duty
also changes propagation through the spine. In the separate
[440 ps root-duty test](../lean/duty.json), raising the root high time
from 220 to 240 ps increased the real gate's timing peak at `f520`
from 1.617 to 1.643 V with 1.15 µm drive. At 255 ps that peak fell
to 1.602 V. The test uses real gates at eight leaves and 7 fF proxies
on the others. Some proxy-loaded leaves miss 1.62 V at all three points.
The local sweep therefore cannot establish a faster rate for the full
tile.

## Use the isolated-cell measurements

The [training table](tt.json) and [held-out table](holdout.json) drive
the [long-stream model](../../../wave-eda/surfing/inset/). Each operation,
load and `trial_id` identifies one 480 ps sequence. The first pulse
initializes the circuit, then every ordered input pair occurs once,
including identical words. `word` uses the first argument as its low bit.
Times are absolute ps within one ngspice run. A different run can
restart at zero. `args_ps`, `fast_ps` and `out_ps` give pairs of
half-supply rise and fall times. A null output means a missing or wrong
sequence. Input overlap covers the first conducting branch of the
extracted network. A false AND needs only the earliest false operand.
In 40 of the 126 training events where that operand led, the result
crossed half supply before the other input.

Training covers 3, 6 and 11 fF per output rail, with fifteen combinations
of input width, phase and skew. The held-out sequences reverse the
transition order, use 4.5 or 8.5 fF and reduce input ramp duration
from 80 to 67 ps. Timing ramps last 100 ps. All devices use TT at
1.8 V, 25 °C and a maximum timestep of 3.731 ps. The controlled ramps
bound the tested combinations. They do not reproduce every connected
pin shape or every preceding sequence.

| Training gate | Events including initialization | Below 90% peak | Missing at 50% | Recovery misses | Accepted |
| --- | ---: | ---: | ---: | ---: | ---: |
| `sbuf` | 225 | 0 | 0 | 0 | 225 |
| `sand` | 765 | 0 | 0 | 0 | 765 |
| `sxor` | 765 | 0 | 0 | 0 | 765 |
| `smaj` | 2,925 | 1 | 0 | 192 | 2,732 |
| `sxor3` | 2,925 | 189 | 2 | 175 | 2,561 |

The two missed parity pulses are included among the low peaks. At
11 fF, with the last operand 100 ps behind the timing edge and 95 ps of
common input high time, the 2→7 and 6→2 transitions reached only
0.86423 V and 0.88593 V. Elsewhere, training peaks reached 1.90580 V,
above the nominal supply. All 1,690 held-out stimuli met the local
pulse and recovery checks. These deliberately sampled counts do not
estimate a statistical error rate.

Recovery requires a sample with both rails below 10% and both evaluation
drains above 90% between the previous last falling control and the next
first rising control, measured at half supply. `ready_ps` is null if no
such sample exists. `gap_v` and `precharge_v` are the separate best
residual rail and restored drain voltages. On three parity events the
separate limits passed at different times, so the simultaneous check
still rejected them. A recovery miss is a warning about margin even
when the next result pulse is correct.

## Reproduce

From `wave-physical`, run `python3 -B surfing/lean_fitted/archive.py`
to regenerate the stimulus frames and verify each archived transition
and its deck. Use the [shared ngspice setup](../README.md) to regenerate
the observed waveforms and compare the tables. Raw sweeps are temporary.

```sh
python3 -B surfing/lean_fitted/measure.py
python3 -B surfing/lean_fitted/measure.py --extended
python3 -B surfing/lean_fitted/measure.py --holdout
python3 -B surfing/lean_fitted/archive.py --combine
cmp build/surfing/lean_fitted/training.json surfing/lean_fitted/tt.json
cmp build/surfing/lean_fitted/holdout.json surfing/lean_fitted/holdout.json
```

Replay the 27 loaded cells from the archived waveforms. The optional
`--extract` check instead needs the original connected run under
`build/surfing/lean/cut2_inset_gds_tt_480_d70`.

```sh
python3 -B surfing/lean_fitted/gap.py --simulate
cmp build/surfing/lean_fitted/gap.json surfing/lean_fitted/gap.json
python3 -B -m unittest discover -s surfing/lean_fitted
```
