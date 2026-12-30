# Launch and store dual-rail data

[The transmitter and receiver](io.spice) convert a held bit to one
positive pulse per launch and retain the most recent bit between
pulses. Include [and.spice](../and.spice) first for the SKY130 primitives.

```spice
Xtx d launch one zero vdd surf_tx
Xrx one zero clear q vdd surf_rx
Cq q 0 6f
```

Hold `d` through the high part of `launch`. A high bit selects `one`
and a low bit selects `zero`. Both rails return low before the next
launch, even when two bits are equal. The receiver inverts the pulses
for a cross-coupled NAND latch and buffers the static output `q`.
Assert `clear` high only when both rails are low. Overlapping rails
are invalid. A missing pulse leaves the old bit stored, so checking
`q` alone can miss a lost transaction. The transmitter has 14 devices
and the receiver has 18. This count excludes the source register and
any downstream sampling flop.
For inputs that feed four or eight AND gates, see the
[shared transmitters](FANOUT.md). For a receiver that captures shorter
pulses with more recovery time, see the [aperture tests](APERTURE.md).

## Check the capture time

[The connected test](boundary.py) launches `01101001` through one
[pulse-assisted buffer](../cells/dual.spice). A single 50% duty root
drives a [timing chain](../pulses/chain.py) with a short first tap.
`f0` launches data, `f1` assists the buffer and `f5` marks when to
read the stored bit. The root, clear and data sources have 30 ps edges.
Data changes on the preceding falling root edge. The test adds 12 fF
to `f0`, 15 fF to `f1` and 20 fF to each later tap, on top of the
chain's 1 fF per wire. Each transmitter rail drives one buffer input
plus 6 fF. Each buffer rail drives one receiver input plus 3 fF.
The receiver drives 6 fF.

The [saved measurements](results.json) use half-supply crossings for
pulse timing. The table gives the shortest passing **sampled** period
and the time `q` is stable around the rising `f5` edge at that period.
Setup runs from the last bit change reaching its new 10% or 90% band
to `f5`. Hold runs from `f5` until the next changing bit leaves that
band. These are available times for a downstream sampler. They exclude
its own requirements. All times are in ps.

| Process, supply, temperature | Period | Root to settled bit | Minimum setup | Minimum hold | Input hold past falling `f0` |
| --- | ---: | ---: | ---: | ---: | ---: |
| TT, 1.80 V, 25 °C | 500 | 368–406 | 96 | 320 | 22 |
| FF, 1.95 V, −40 °C | 315 | 232–252 | 72 | 190 | 9 |
| SS, 1.40 V, −40 °C | 1500 | 1110–1227 | 215 | 1068 | 69 |

At 450, 280 and 1350 ps respectively, `q` still matched but `d`
changed before `f0` fell. At 250, 175 and 750 ps, `f1` rose only once
for eight inputs. The test checks each rail's order, pulse count,
90% peak and return to 10%. It also checks recovery of both dynamic
nodes and delayed reset gates before the next input, and clears the
stored high bit after drain.

At 1000, 700 and 3000 ps respectively, sampling early at `f2` reads
`00110100`, one bit behind. At SS even `f4` reads `0x10x00x`.
Here `x` means the voltage is between 10% and 90% of supply. The
output becomes valid at different times for each bit. To sample a
word, intersect the stable intervals of all its receivers.

## Use the receiver limits

The `envelope` entries in [results.json](results.json) give nominal
transmitter delay from `f0` and pulse width at the longest tested period.
They also set receiver limits for event simulation. Pulse width and
the low gap from one pulse's fall to the next rise use half-supply
crossings. From a rail's rising crossing, `max_settle_ps` allows time
to enter the new logic band and `min_contamination_ps` gives the
earliest modeled departure from the previous band.

| Corner | TX delay | TX width | Minimum RX width | Minimum gap | Latest settle | Earliest change |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| TT | 69.5 | 175 | 120 | 100 | 220 | 100 |
| FF | 42 | 116 | 80 | 70 | 140 | 60 |
| SS | 211 | 595 | 425 | 300 | 700 | 350 |

An isolated receiver test alternates `1010` with three widths and
three low gaps per corner and checks the modeled limits. Six shorter
pulse trials at the minimum gap include failures through 90 ps at TT,
48 ps at FF and 255 ps at SS. Linear edge durations are 80, 55 and
250 ps respectively, shortened to width minus 1 ps for very short
pulses. These limits cover the sampled loads and waveforms. A different
pulse shape, receiver load or wire delay needs another check.

## Reproduce

From `wave-physical`, run the offline tests with Python 3.10+.

```sh
python3 -B -m unittest discover -s surfing/io
```

To repeat the transients, use [the pinned SKY130 models](../README.md#reproduce)
and ngspice. The script fetches any missing models and writes decks,
logs, traces and the summary under `build/surfing/io/`.

```sh
python3 -B surfing/io/boundary.py
cmp surfing/io/results.json build/surfing/io/results.json
```
