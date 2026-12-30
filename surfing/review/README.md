# Measure timing correction along a data path

Compare the shift at the inputs with the shift at a dependent output.
Hold the root clock fixed. Repeat the same change with the local timing
inputs grounded to see how much the data path corrects on its own.

## Load the transmitters that feed a result bit

[phase.py](phase.py) follows the low result bit through a full dot
product. Its inputs are the low bits of all eight operands. At each
transmitter, changing both output wire capacitances from 1 to 21 fF
delays whichever rail fires. This also changes the pulse shape. All
the other wires, the input words, and the single clock source keep
their original values.

Each single-dot comparison uses four transients. First subtract nominal from
loaded with the timing tree connected. Repeat that subtraction with
every **internal** gate's timing pin grounded. In this control the same
tree still drives the transmitters, and a 3 fF capacitor per disconnected
pin loads its other branches. The capacitors approximate a gate load.
They cannot reproduce the Miller current of an active device.

The data measurement is the shift in rising half-supply crossing time
for the same word and rail. A separate measurement subtracts the
corresponding shift on the local timing branch. Neither wraps by the
launch interval. The last XOR measures correction through arithmetic,
and the final pulse measures the effect of the ten additional relays.
For a changing stored bit, the check also compares receiver transitions.

### Four launches at TT

The [v1 measurements](phase_dot4_v1.json) show a delay that first
grows and then shrinks on the assisted path. These ranges cover every
selected gate and launch in a stage. Positive values mean the loaded
case arrived later.

| Observation | Assisted shift (ps) | Grounded shift (ps) |
| --- | ---: | ---: |
| Eight transmitters | 33.12–33.42 | 33.18–33.47 |
| First relays | 38.61–40.63 | 51.90–54.11 |
| Four AND gates | 27.86–31.95 | 52.68–53.49 |
| Last XOR, node 273 | 14.13–15.92 | 52.23–52.65 |
| Final relay, node 475 | 9.08–11.05 | 52.21–52.70 |
| Receiver Q0, one change | 9.40 | 52.47 |

The assisted timing branches moved by at most 1.42 ps. The residual
shift at the last relay relative to its own timing edge was 9.22–11.19 ps.
Most of the correction occurred before the last four relays. At the
last XOR's half-supply output crossing the timing pin was at 59–72% of
supply in the nominal run and 76–84% in the loaded run. At each of the
last four relay crossings it was below 10% in both runs.

All 576 pulses in the selected path passed the count, polarity and
amplitude checks across the four cases. The two assisted runs stored
`0, 900, 333, 155`. **Both grounded controls failed on other bits.**
The nominal control stored `0, 516, 333, 283`, and the loaded control
stored `0, 516, 525, 27`. Their `failure` records retain the first
rejection, sub-90% pulses and wrong rail sequences. The shift comparison
therefore applies to bit zero. It does not establish a throughput for a
working unassisted dot product.

### Six launches at TT

The [v1b comparison](phase_dot4_v1b.json) repeats the test with
0.95 µm NMOS timing-chain inverters and six launches. The TX delay
initially grows at the first relays in both cases. With assistance
the residual falls through the arithmetic and the ten output relays.

| Observation | Assisted shift (ps) | Grounded shift (ps) |
| --- | ---: | ---: |
| Eight transmitters | 32.88–33.28 | 33.07–33.33 |
| First relays | 38.83–41.09 | 51.29–53.82 |
| Four AND gates | 29.73–33.65 | 51.95–52.96 |
| Last XOR, node 273 | 14.47–17.52 | 51.29–52.16 |
| Final relay, node 475 | 5.80–7.29 | 51.32–52.18 |
| Receiver Q0, rise / fall / rise | 5.73 / 6.76 / 6.87 | 51.81 / 51.82 / 52.05 |

The assisted timing edges moved by at most 0.93 ps. Referenced to
the local timing edge, the last relay shifted by 5.69–7.24 ps.
All 864 selected data pulses passed. Both assisted runs stored
`0, 900, 123, 552, 471, 471`. Both controls failed outside the
selected path. They stored `0, 516, 59, 40, 23, 215` at nominal
load and `0, 516, 3, 0, 7, 7` with the extra capacitance.

## Compare simultaneous arrivals across the 2×2 tile

The [grouped TT tile](phase_tile_grouped.json) launches four words
900 ps apart. Both rows receive the same operands and both columns
receive the same operands, producing the same arithmetic in every dot.
Add 20 fF to each rail of the eight low-bit transmitters for row 0
and column 0. Dot `[0,0]` sees all eight delayed inputs and dot `[1,1]`
sees none. Each off-diagonal dot shares four delayed inputs. That
sharing rules out using the off-diagonal dots as a second fully loaded
and unloaded pair.

The comparison subtracts the `[1,1]` arrival from the simultaneous
`[0,0]` arrival at the corresponding gate. The code checks the operation,
ordered inputs and rail polarity at each matched gate. Local timing
arrivals differ by at most 0.76 ps between these assisted bit-zero paths.
The grounded control keeps the same four words and all wire loads.
Only the 1,936 internal timing connections change, each replaced by
a grounded gate input and a 3 fF load on its timing branch.

| Observation | Assisted gap (ps) | Grounded gap (ps) |
| --- | ---: | ---: |
| Eight transmitters | 33.12–33.42 | 33.19–33.47 |
| First relays | 38.58–39.92 | 52.15–52.44 |
| Last XOR | 9.35–11.62 | 52.47–52.76 |
| Final relay | 2.52–2.92 | 52.62–52.86 |
| Stored Q0 minus Q30, rise / fall | 2.51 / 2.64 | 52.65 / 52.71 |

The final assisted gaps are smaller than the 5 ps maximum step.
The [saved samples](tile_samples.json) also bound the change without
interpolation. Each transition lies between consecutive samples on
opposite sides of half supply. Subtracting the latest possible reference
crossing from the earliest loaded crossing gives a lower bound. Reversing
the two endpoint choices gives an upper bound.

| Observation | Assisted bounds (ps) | Grounded bounds (ps) |
| --- | ---: | ---: |
| Transmitters | 25 to 35 | 25 to 35 |
| Last XOR | 4 to 15 | 45 to 60 |
| Final relay | −5 to 10 | 45 to 55 |
| Stored bit | 0 to 10 | 45 to 60 |

Even with the full sampling uncertainty, the assisted output gap is
at most 10 ps in magnitude for a transmitter gap of at least 25 ps.
With the same data connections and assistance disabled, the output
gap is at least 45 ps. The selected bit follows the same sequence in
both dots in both runs.

The assisted tile passes all 8,000 data pulse checks. Each dot stores
`0, 900, 123, 552`. The [unperturbed tile](../tile/grouped/tile.json)
shares the first two launches, on which the corresponding low-bit
paths have equal interpolated arrival times in all four dots. Comparing
`[0,0]` across the two runs gives 2.83 and 2.92 ps of final shift
on those launches. The later operands differ across runs, so the
four-word comparison uses only simultaneous events.

**The grounded tile fails outside the compared paths.** It has 237
pulses below 90% of supply and 460 nodes with missing or incorrect
rail sequences. Node 1982 in the half-loaded `[1,0]` dot loses all
four low-bit pulses. Seven receiver readings across the final three
words fail the 10% or 90% voltage check. For each rejected word,
`word` is `null`, `unsettled_uv` retains the two samples around the
read and `settled_high` marks the stable high bits. In this failed
control `stable_ps` covers only Q0 and Q30.

## Check when the timing pulse reaches the last gate

The [nominal crossings](corners.json) compare each result rail's
half-supply rise with the rising timing edge on that same gate. A
negative midpoint difference means the data arrived first. This
measurement shows timing alignment. The load experiment above tests
whether a shift at an earlier stage contracts.

| Circuit | Launch interval (ps) | Result pulses seen / expected | Data rises before timing reaches 10% | Data minus timing midpoint (ps) |
| --- | ---: | ---: | ---: | ---: |
| [v1 TT](../tile/dot4.json) | 1,000 | 40 / 40 | 34 | −118.1 to −6.2 |
| [v1 FF](../tile/dot4_ff.json) | 700 | 38 / 40 | 38 | −114.0 to −28.6 |
| [v1 SS](../tile/dot4_ss.json) | 3,000 | 40 / 40 | 2 | −103.5 to +146.8 |
| [v1b TT](../tile/v1b/dot4.json) | 1,000 | 60 / 60 | 11 | −57.6 to +25.9 |
| [Repaired FF](../tile/repair/dot4_ff.json) | 700 | 40 / 40 | 0 | −18.2 to +17.8 |
| [Repaired FF at 600 ps](../tile/repair/dot4_ff_period600.json) | 600 | 40 / 40 | 0 | −18.2 to +17.8 |
| [Eight TT stress words](../tile/witness/dot4_tt.json) | 1,000 | 78 / 80 | 60 | −116.9 to −4.2 |
| [Repaired TT, same eight words](../tile/witness/dot4_tt_repair.json) | 1,000 | 80 / 80 | 0 | −14.5 to +46.1 |
| [Tapered FF, six words](../tile/tapered/dot4_ff.json) | 700 | 60 / 60 | 21 | −52.9 to +11.0 |

The v1 circuits use the same four words. The v1b run uses six launches,
including a repeated word, so its count also reflects a different
workload. Crossings use linear interpolation. At SS, the two data rises
that precede the timing pulse's 10% crossing lead it by less than 8 ps,
within the 14 ps maximum simulation step.

**The v1 FF run loses two pulses on bit 8.** The final XOR at node 474 receives
both inputs on each launch. For the expected sums of 900 and 155,
the selected inputs are simultaneously above half supply for only
35.273 and 19.106 ps. The local timing pin reaches 10% of supply
32.502 and 44.465 ps after these intervals end. The selected outputs
peak at 0.912 and 0.255 V, below the 0.975 V midpoint. The receiver
holds its previous bit, giving 644 and 411. The table includes only
the 38 crossings that occurred. Each must fall within half a launch
interval of exactly one local timing edge.

The [tapered chain](../pulses/sizing.py) keeps the first two inverter
pairs at 0.8 µm NMOS width and uses 1.15 µm for the rest. With the same
four FF launches, the two overlap intervals grow to 73.516 and
62.671 ps. The local timing pulse reaches 10% of supply 70.054 and
60.909 ps **before** those intervals end. All four stored sums are
correct. The change affects both the relative timing of the XOR inputs
and the XOR's local timing pulse. At a 600 ps interval, every new
data launch also precedes the previous word's first output rise by
50.93–59.11 ps.

**The four TT launches miss a separate bit-8 failure.** On the
eight-word stress burst the XOR inputs overlap for 44.886 and
39.930 ps on two launches. The timing pin reaches 10% of supply
14.979 and 7.595 ps before those intervals end. The expected low
rails still fall short of the 0.9 V midpoint, peaking at 0.874 and
0.604 V. The receiver holds bit 8 high, storing 505 and 504 in place
of 249 and 248. Timing overlap by itself cannot certify the output.
With the same tapered chain used for the FF repair, these two input
intervals widen to 96.193 and 97.133 ps. Both low rails reach 1.89 V.
The eight results are correct and every output rises after its
timing input reaches 10% of supply.

## Check the previous word

The [ten-stage adder](../arithmetic/README.md) receives seven copies of
`3 + 1`. Launch 3 arrives early and launch 6 arrives late. Each follows
two copies at the nominal offset, so both tests exercise the same rails
after the same recent input sequence. The four input bit pairs use
ideal voltage sources. The assisted circuit uses one transistor timing
chain. With assistance off, the same data gates have grounded timing
inputs and the chain is omitted.

For each result bit, subtract the third pulse's rising half-supply
crossing from the sixth pulse's, then subtract three launch intervals.
The [measurements](adder.json) give the following separations in ps.

| Corner | Interval | Input separation | Assisted s0, s1, s2 | Grounded s0, s1, s2 |
| --- | ---: | ---: | ---: | ---: |
| TT | 550 | 60 | 4.61, 2.19, 2.01 | 59.93, 59.90, 59.91 |
| FF | 360 | 40 | 3.66, 1.79, 1.41 | 39.98, 39.96, 39.99 |
| SS | 1,600 | 180 | 1.29, 2.04, 2.39 | 179.82, 179.87, 179.79 |

All six runs produced seven sums of 4. A single read offset also has
to work across bits and launches. Relative to the nominal clock schedule,
the assisted results share a sampled interval above 90% of supply from
757 to 824 ps at TT, 474.5 to 510.5 ps at FF and 2,265 to 2,515 ps at SS.
With grounded timing inputs, the latest valid start exceeds the earliest
end by 16, 15 and 8 ps respectively. These are pulsed outputs with 6 fF
loads. There is no receiver in this experiment.

## Reproduce the measurements

Run from `wave-physical`. The first command checks the saved inputs,
outputs, deck hashes and separation arithmetic offline. For transients,
use the [ngspice and device model setup](../README.md#reproduce-the-isolated-gate-and-six-stage-control).
The recorded runs used ngspice 45.2.

```sh
python3 -B surfing/review/adder.py
python3 -B surfing/review/corners.py
python3 -B surfing/review/phase.py dot4 v1 --check surfing/review/phase_dot4_v1.json
python3 -B surfing/review/phase.py dot4 v1b --check surfing/review/phase_dot4_v1b.json
python3 -B surfing/review/phase.py tile grouped --check surfing/review/phase_tile_grouped.json
python3 -B surfing/review/replay.py
python3 -B -m unittest discover -s surfing/review
python3 -B surfing/review/adder.py --simulate
cmp surfing/review/adder.json build/surfing/review/adder.json
```

`corners.py --collect` reads the [tile runner](../tile/run.py) traces
under `build/surfing/tile`. The directory names match the linked
archives in the timing table without the `.json` suffix. It verifies
the sample hashes and writes `build/surfing/review/corners.json`.
Keep the failed transients for both the FF and TT cases.

To run the four dot-product cases, choose `v1` or `v1b`. Each case
gets a separate directory. The script reuses a completed trace only
after checking the deck and measurements.

```sh
python3 -B surfing/review/phase.py dot4 v1 --simulate on on_loaded off off_loaded --collect
```

For the paired tile, reuse the ordinary grouped run for the two
matching baseline launches. The next command simulates both loaded
cases, then checks the three traces. The last command writes
`build/surfing/review/grouped/tile/tt/tile_samples.json`. It verifies
the raw sample hashes against the saved phase study before exporting
time in fs and voltage in µV for the selected rails, local timing
branches, root clock and stored bits.

```sh
python3 -B surfing/tile/run.py tile --variant grouped
python3 -B surfing/review/phase.py tile grouped --simulate on_loaded off_loaded --collect \
  --reference build/surfing/tile/grouped/tile
python3 -B surfing/review/replay.py --collect
```

In `build/surfing/review/v1/dot4/tt/phase.json`, `rows` holds the
events for each observed node in launch order. Each event records the
absolute data rise and local timing rise in fs, the local timing voltage
as a fraction of supply at the data rise, the data pulse width in fs
and the active bit. Each `stages_fs` entry gives the signed ranges of
data shift, local timing shift and their difference across the nodes
and launches in that stage.

Use `--collect` to remeasure existing raw traces. The load experiment
checks pulse counts, polarity, reset and peak levels throughout the
circuit, plus input ordering along the selected bit's path. A grounded
control with a failure elsewhere remains eligible for a timing comparison
only if every selected gate and receiver passes. The sample hashes cover
the variable names and binary samples, excluding ngspice's date header.
Interpolated crossing times carry extra digits so small differences
survive subtraction. The TT dot runs use at most 5 ps between samples.
