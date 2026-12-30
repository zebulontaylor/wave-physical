# Supply sensitivity of a pulsed adder

When both supplies dropped by 10%, the timing of the assisted sum
relative to its local tap changed by at most 12.39 ps. The tap itself
arrived up to 151.04 ps late. Two receiver bits missed the two-period
read on `3+3`, even though every pulse arrived on the correct rail.
Extending the timing chain recovered both bits. The
[local capture flops](#capture-the-result-in-flops) stored all five
sums, but their outputs missed a fixed read three periods after launch.

## Separate the logic and timing supplies

The [sweep](sag.py) uses the [ten-stage adder](../arithmetic/README.md#check-the-stored-results)
at TT, 1.8 V and 25 °C. Launch `0+0`, `3+3`, `1+0`, `1+1` and
`3+0` at 550 ps intervals, starting at 500 ps. One clock drives eleven
[taps](../pulses/README.md). Tap `f0` triggers the four transmitters.
Taps `f1` through `f10` assist 39 dual-rail gates. In the off control,
tie all 39 assist pins low and add 5 fF per disconnected gate to its
tap as an approximate replacement load. Keep the same transmitters,
receivers, data devices and clock chain in both cases.

Drop the arithmetic supply, the timing supply or both from 1.80 V to
1.62 V over 900–1000 ps, hold until 2000 ps and recover by 2100 ps.
All I/O circuits and external sources stay at 1.80 V. The sag is
prescribed, independent of circuit current.
[Winters and Greenstreet, §7](https://www.cs.ubc.ca/~mrg/mypapers/micro03.pdf#page=11)
used a 3 nH series inductor with a homogeneous self-timed ring. This
clock-driven experiment measures sensitivity to a chosen disturbance.
It supplies no package model, extracted power network or failure probability.

## Measure arrival and stored results

The table compares the same bit and launch with the quiet run of
the same circuit. Sum shift is the largest delay of a result rise.
Phase shift is the largest absolute change in the time from `f10` to
that rise. Setup is the smallest time from a stored bit settling to
the start of the ±20 ps observation band. All values are in ps.

| Assist | Sag | Sum shift | Phase shift | Setup at 1100 | Setup at 1200 | Setup at `f10` + 400 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| On | None | 0 | 0 | 98.48 | 198.48 | 146.87 |
| On | Logic | 34.77 | 34.74 | 55.51 | 155.51 | 103.93 |
| On | Timing | 101.89 | 68.66 | −3.02 | 96.98 | 151.33 |
| On | Both | 163.43 | 12.39 | −70.92 | 29.08 | 128.51 |
| Off | None | 0 | 0 | −39.22 | 60.78 | 17.46 |
| Off | Logic | 159.43 | 159.43 | −196.65 | −96.65 | −139.97 |
| Off | Timing | 21.39 | 132.53 | −60.55 | 39.45 | 39.07 |
| Off | Both | 176.12 | 49.18 | −213.93 | −113.93 | −3.47 |

At 1100 ps, the off control misses five of 15 Q checks before adding
noise. At 1200 ps both quiet controls pass. A logic-only sag then
causes two misses without assist and none with assist. With timing-only
sag the assisted sum is more sensitive to the timing supply. In the off
control only the transmitters rely on the timing path.

A fixed read at 1375 ps, the next falling-edge time, passes all eight
cases. It costs half a period of extra latency and leaves as little as
36.57 ps of hold time beyond the guard in the assisted circuit.

## Generate a read strobe

In the two quiet circuits, the latest settling time plus the guard
is 382.54 ps past the associated `f10` rise. The smallest average hop
from `f0` through `f10` is 66.57 ps. Round the ratio up to six hops.
The final column above tests the hypothesis that a read follows
`f10` by a fixed 400 ps, six times that average rounded up to a whole ps.

The `*_strobe*` decks extend the [chain](../pulses/chain.py) by six
loaded stages on the same timing supply. They add 60 transistors for
1,334 total. Each extra tap drives 21 fF including wire. The rising
edge of `f16` sets the observation time, with no extra offset.

| Sag | Assisted setup / hold (ps) | Off setup / hold (ps) |
| --- | ---: | ---: |
| None | 161.69 / 248.37 | 24.07 / 355.14 |
| Logic | 118.68 / 251.66 | −133.36 / 369.51 |
| Timing | 166.57 / 148.45 | 46.29 / 213.64 |
| Both | 155.09 / 156.86 | 12.16 / 258.55 |

The assisted strobe follows the common sag. Without assist, slowing the
logic alone leaves the strobe early for bits 1 and 2 of `3+3` and bit 0
of `1+0`. The strobe can also compress the read interval. Under timing
sag, two assisted strobes arrive just 460.29 ps apart.

These are available times around an observation edge. A flip-flop also
needs adequate clock width and slew. Even with quiet supplies the
loaded `f16` has a 42 ps rising transition at 20–80%, outside the
[direct-clock screen](../sync/README.md#capture-checks) of 10–20 ps.

## Read the latch measurements

The [results](results.json) use a fixed 0.90 V crossing for pulse timing.
Each gate must emit one pulse on the expected rail per launch, after its
trigger and before a full period elapses from that trigger. A pulse must
reach 90% of its driver's instantaneous supply. The inactive result rail
must stay below 30% of the receiver supply during the active pulse.

For each Q transition, `q_changes` records the zero-based launch index,
departure from the previous 10% or 90% band, half-supply crossing and
entry into the new band. Times are absolute ps. The checker rejects missed
or extra changes and associates each change with its result pulse.
In `observation`, keys `0`, `100` and `275` offset the read from two
periods after launch. The last corresponds to the next falling-edge
time. Key `f10` uses the estimated lag and `f16` uses the transistor
strobe. Hold runs from the end of the band to the next departure.
The receivers are latches. The experiment measures Q at each proposed
edge and omits any downstream sampling flop.

## Capture the result in flops

The [capture circuit](capture.py) drives three `dfxtp_1` clock pins
from `f16`. Its 21 fF observation load becomes 10 fF plus a two-inverter
driver on the quiet 1.8 V supply. A 3 µm NMOS and a 4 µm PMOS widen
the high pulse. Two parallel inverters, each with a 3 µm NMOS and
a 6 µm PMOS, drive the clock. Each driver output has 1 fF of wire. Each receiver drives a D input plus 6 fF
and each capture Q drives 6 fF. This brings the assisted circuit to
1,412 transistors. The [HD models](../reference/hd.py) use regular
360 nm NFETs for the four special pass devices per flop. The static
TX data inputs still come from ideal sources.

The direct TT [register checks](../sync/README.md#capture-checks)
require 167 ps of setup and 26 ps of hold, with 209 ps high and
247 ps low at the capture pins. Clock and data 20–80% transition
ranges are 10–20 ps and 10–80 ps. The [measurement](capture.json)
reads Q at 90% of each local clock interval, using 550 ps as the final
interval. Each bit must be within 10% of the expected supply rail.
The flops have no reset. After the first read, only the expected
output changes are allowed.

All four runs at a 2 ps maximum step captured `0, 6, 1, 2, 3`.
The table gives the shortest time between capture edges and minimum
margins beyond the direct TT requirements, in ps.

| Sag | Spacing | Setup | Hold | Clock high | Clock low |
| --- | ---: | ---: | ---: | ---: | ---: |
| None | 550.00 | 56.59 | 192.91 | 8.08 | 85.92 |
| Logic | 550.01 | 12.57 | 196.92 | 8.08 | 85.92 |
| Timing | 460.10 | 61.25 | 93.90 | 2.12 | 0.62 |
| Both | 460.11 | 50.10 | 101.40 | 2.12 | 0.64 |

Repeating the last two cases at a 1 ps maximum step preserves all
captures. The smallest low margin drops from 0.616 to **0.584 ps**.
Both values are below one simulation step. The 20–80% clock slews
span 12.753–14.124 ps over all six runs. Bounding the same Liberty
tables on the smaller [10–16 ps interval](clock16.json) gives 8.10 ps
high and 5.58 ps low margin. The pass flags still use the original
10–20 ps screen.

The local clock moves with the supply. At the root, a fixed read three
periods after launch still misses bits 1 and 2 of `3+3` when the timing
supply drops. The last capture output settles about 1665 ps after launch
in both timing-sag cases, past the 1650 ps read even before its ±20 ps
guard. The three output pins stay valid together for at least 170 ps
before the next local edge. A synchronous consumer needs its own
timing check.

## Reproduce

Run from `wave-physical` with Python 3.10+. The first command checks
deck hashes and replays the saved receiver timings offline. The other
commands use ngspice with the [pinned models](../README.md#reproduce-the-isolated-gate-and-six-stage-control).

```sh
python3 -B -m unittest discover -s surfing/supply
python3 -B surfing/supply/sag.py
cmp surfing/supply/results.json build/surfing/supply/results.json
python3 -B surfing/supply/capture.py
cmp surfing/supply/capture.json build/surfing/supply/capture.json
```

Use `sag.py --quick` for both quiet controls and the assisted logic sag.
Use `capture.py --quick` for the capture flops under a shared sag. Both
scripts retain the decks, logs and binary traces in `build/surfing/supply/`
beside `quick.json` or `capture_quick.json`.

The latch study used ngspice 45.2 with a 4 ps maximum timestep and
linear interpolation at threshold crossings. Two 2 ps repeats retain
the same misses. For timing sag with assist, the setup margin at
1100 ps changes from −3.02 to −2.48 ps. For shared sag without assist,
the margin at `f10` + 400 ps changes from −3.47 to −3.31 ps.

To reproduce the [narrower clock slew bound](clock16.json), set
[`SKY130HD`](../../README.md#map-and-time-the-designs) and compare the
interpolated Liberty values. A match produces no output.

```sh
python3 -B - <<'PYCODE' | cmp - surfing/supply/clock16.json
from pathlib import Path
import json
import os
from surfing.sync.limits import extract
print(json.dumps(extract('tt', Path(os.environ['SKY130HD']), 16), indent=2))
PYCODE
```
