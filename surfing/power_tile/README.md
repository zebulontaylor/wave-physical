# Measure lower-bias logic on a registered 2×2 tile

On [six matrix products](evidence/matched/results.json), the replacement
tile used **216.09 pJ per occupied cycle**, 23.5% below the original
surfing tile. It accepted inputs 2.18× as often as `pipe2d` and needed
**9.02× its energy per occupied cycle**. A 4× target is 95.79 pJ.
Across the burst it used 11.75× the energy per result.
These measurements include a change in launch spacing and register
schedule along with the logic replacement.

| TT measurement | [`pipe2d`](../matched_power/README.md) | [Tight](../readout/REGISTERED.md) | [Weak](evidence/matched/power.json) |
| --- | ---: | ---: | ---: |
| Launch period (ps) | 2,385 | 624 | 1,095 |
| Useful launches + drain clocks | 6 + 2 | 6 + 3 | 6 + 3 |
| Capture edge relative to launch | 2 | 3 | 2 |
| Burst energy (pJ) | 163.96 | 2,534.31 | 1,926.21 |
| Burst energy per result (pJ) | 27.33 | 422.39 | 321.04 |
| Occupied cycle mean (pJ) | 23.95 | 282.32 | 216.09 |
| Changed-input occupied mean (pJ) | 29.79 | 285.16 | 219.62 |
| Occupied power (mW) | 10.04 | 452.44 | 197.35 |
| Whole-burst power (mW) | 8.41 | 325.25 | 143.32 |

**The original Tight circuit fails the nine-word stress test at 624 ps.**
It returns all 360 expected bits, but [four driver pairs and eight sink
pairs miss reset](../readout/REGISTERED.md#check-the-reset-failure-at-624-ps).
In particular, `n379` stays at 0.41381 V before the eighth pulse. The
six-word Tight column shows energy on the shorter, passing sequence.

## Check both bursts at the selected period

At 1,095 ps the same Weak circuit passes the six reference inputs and the
[nine adversarial inputs](evidence/stress/results.json). Each registered
word matches the 40-bit reference at 3,425, 3,445 and 3,465 ps after launch.
The [comparison](evidence/comparison.json) keeps the two sequences
separate. Only the six-word case matches the pipeline traffic.

| Electrical check | Six words | Nine stress words |
| --- | ---: | ---: |
| Correct bits at each read | 240/240 | 360/360 |
| Common settled interval (ps) | 2,935.5–3,675.5 | 2,935.5–3,675.5 |
| Latch setup / hold margin (ps) | 21.014 / 821.251 | 20.981 / 821.256 |
| Transmitter lead / trail margin (ps) | 9.096 / 482.473 | 7.769 / 480.754 |
| Output flop setup / hold margin (ps) | 253.311 / 158.480 | 251.311 / 153.491 |
| Ordered driver pulses | 11,016 | 14,688 |
| Weakest pulse peak (V) | 1.69048 | 1.67129 |
| Highest joint reset trough (V) | 0.00467 | 0.00555 |
| Quiet tail (ps) | 2,319.5 | 2,314.5 |
| Total VDD energy (pJ) | 1,926.21 | 2,597.95 |

The [stress record](evidence/stress/recovery.json) keeps the voltage of
each rail when the higher one reaches its minimum between pulses. Both
must fall below 0.18 V at the same sample. In the original failing gap
after zero-based launch 6, the higher voltage on pair 379 reaches
−5.94 mV with the new circuit, a slight undershoot below ground. The
worst receiving pair anywhere in the stress trace reaches 5.55 mV at
`pin_xg668_bf`. All pulses reach at least 1.62 V. The smallest transmitter
lead margin is 7.769 ps, close to the 5 ps maximum simulation step.
These TT bursts cover the specified inputs and clock waveform. They
do not establish a minimum period or a bound on variation.

## Compare the same input sequence

The [reference integrator](../matched_power/energy.py) partitions the
signed VDD current at the rising clock edges. All three measurements
use 1.8 V, 25 °C, a 5 ps maximum step, 80 ps clock and data ramps and
6 fF at each output. Product 6 repeats product 5. Occupied intervals
begin at zero-based edges 3, 4 and 5. Only the first two of those inputs
change. Including edge 2, when both two-cycle designs already produce a
result, gives 216.49 pJ for Weak and 26.16 pJ for `pipe2d`. These short
bursts do not predict arbitrary activity patterns.

The burst includes startup, held drain launches and settling. The Weak
transient ends 4,480 ps after its last clock edge (13,440 ps total).
The last full clock interval ends 3,385 ps before that stop. The remaining
tail costs 80.04 pJ, already included. The other two measurements end
2,600 ps after their last clock edges. All exclude energy from the ideal
external clock and data sources, supply distribution and stall control.
The ideal root drives 162.297 fF of wire and 24 clock-buffer inputs on the
tile. Its on-tile buffer and distribution energy comes from VDD.

Three independent `pipe2d` lanes at 3,285 ps could match the tile's
aggregate input rate. Dividing 23.95 pJ by 1,095 ps gives an estimated
21.87 mW across those lanes. That projection assumes the measured
per-operation activity and energy, and omits extra routing, stream
distribution, merging and the change in leakage time.

## What changes in the circuit

[The experiment](run.py) rebuilds the coupled [registered tile](../readout/REGISTERED.md)
with the [Weak arithmetic cells](../boost_power/README.md). It checks the extracted
SPICE pin order, signal directions, row height and manifest hashes against
the original Tight library. All 968 arithmetic cells change by master.
Relays and AND gates lose their bias transistors. Parity and majority cells
use smaller bias transistors and weaker output pull-downs.

The [load rule](../boost_power/loads.py) selects a stronger three-input XOR
when either rail sees more than 20 fF of wire capacitance, including all
incident coupling. The largest loads are 12.467 fF on the pilot and 15.821 fF
on the tile. Neither route needs that substitution under this rule.
SPICE includes the individual cell parasitics and receiving transistors.

The circuit uses the original Tight signal wires for arithmetic, clocks,
reset and data, including all 27,128 coupling capacitors on the tile.
The 64 launch latches, 40 output flops, clock buffers, data drivers,
transmitters and receivers stay in place in the circuit model.
The sum of replacement footprints projects 48,396.416 µm² including
5,014.810 µm² of HD cells. The original occupies 57,845.478 µm².
Cell widths and pin locations change. A physical comparison requires
new placement, routing and extraction. These transients cannot establish
timing or area on a new layout.

## Choose a period before running the tile

The [registered single dot](evidence/dot624/results.json) at 624 ps
returns all 60 expected bits with 52.003 ps of guarded setup and
34.681 ps of guarded hold. Two driver pairs and six load pairs
miss reset. The [worst load](evidence/dot624/recovery.json) stays at
0.30072 V between pulses, above the 0.18 V limit. This setting fails.

The [period selector](measure.py) uses the dot's sampled D transitions
for a different capture schedule. Subtract the largest measured local
clock delay from the start of each transition and the smallest from its
end, relative to the input launch. The earliest start is 1,320.583 ps
and the latest end is 1,648.271 ps. For capture at edge `n+k`, the old
value must survive edge `n+k−1` by 38 ps and the new one must settle
172 ps before edge `n+k`. The resulting integer period limits are

| Capture | Minimum period (ps) | Maximum period (ps) |
| --- | ---: | ---: |
| n+2 | 911 | 1,282 |
| n+3 | 607 | 641 |

Choose the smaller feasible capture index and round its midpoint to a
5 ps grid. Both full-tile runs use **1,095 ps**, with the same 303 ps
high time and input transitions centered 135 ps before the rising edge.
The dot only predicts a timing interval. The full transient checks whether
the wider spacing and the new loads satisfy every launch, pulse and
capture guard. The output read follows edge `n+3` by 160 ps, or 3,445 ps
after the original launch. All 40 bits must hold together for ±20 ps
around that instant. Three extra clocks hold the last operand in both
bursts, so the output check includes one redundant capture that earns
no additional useful result.

## Replay the evidence

Run these commands from `wave-physical`. The verifier checks the pilot
selection against the sampled D and clock events, replays the pin checks,
checks pulse counts and reset witnesses, and integrates the saved VDD
samples. The complete internal traces require a fresh simulation.

```sh
python3 -B -m surfing.power_tile.verify
python3 -B -m unittest discover -s surfing/power_tile
```

For new measurements use the [dot and tile route builds](../registered_route/README.md)
and the pinned model environment used by the [registered checks](../readout/REGISTERED.md).
Run one ngspice process at a time. The dot exits 1 because reset fails.
The first tile command reads the dot's report and waveform. Both tile
runs use the exact same pilot digest. Keep all three directories until
archival finishes.

```sh
work=$(mktemp -d /dev/shm/power-tile.XXXXXX)
nice -n 15 python3 -B -m surfing.power_tile.run "$work/dot624" --block dot --simulate
nice -n 15 python3 -B -m surfing.power_tile.run "$work/matched" --from-dot "$work/dot624" --simulate
nice -n 15 python3 -B -m surfing.power_tile.run "$work/stress" --from-dot "$work/dot624" --stress --simulate
python3 -B -m surfing.power_tile.verify --archive "$work" --out "$work/new-evidence"
```

Omit `--simulate` to remeasure an existing transient. The archive command
checks every staged input against the generated circuit and records the
current samples, pin events, pulse summaries and reset witnesses. It keeps
all rail pairs that fail the joint reset check and the original 624 ps
stress witnesses, including their drain intervals.
