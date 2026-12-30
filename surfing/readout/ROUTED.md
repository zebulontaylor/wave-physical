# Capture a routed four-product dot every 640 ps

The [inset](routed.json) and [generated tight](tight.json) cores each
returned all 60 expected bits through a bank of ten SKY130 output
flops at TT, 1.8 V and 25 °C. Each core uses its own extracted signal
wires, including coupling. The 32 launch latches, ten capture flops and
their drivers use transistor models with lumped wire loads. The
estimates below include those boundary cells. Their placement, wire
parasitics and upstream clock source remain outside this experiment.
The [registered route](REGISTERED.md) measures those boundary wires.

| Measurement | Inset | Generated tight |
| --- | ---: | ---: |
| Signal resistors | 2,097 | 2,163 |
| Ground and coupling capacitors | 2,786 and 5,889 | 2,853 and 6,936 |
| External data transition center relative to launch (ps) | −143 | −174 |
| Data lead / trail margins at transmitter (ps) | 23.472 / 20.179 | 26.913 / 10.518 |
| Lowest data pulse peak (V) | 1.76272 | 1.75408 |
| Highest inter-pulse trough (V) | 0.17623 | 0.04546 |
| Pulse width at SR latch input (ps) | 311.783–514.332 | 319.512–512.429 |
| DFF setup / hold margins (ps) | 25.244 / 61.110 | 62.203 / 28.981 |
| Local clock high / low margins (ps) | 65.763 / 42.081 | 74.900 / 46.946 |
| Common registered read after launch (ps) | 2532.5–2870.5 | 2617.5–2940.5 |
| Quiet interval at end (ps) | 274.5 | 259.5 |
| Supply energy across nine clocks and drain (pJ) | 638.699 | 648.918 |
| Core cell area (µm²) | 13,728.1664 | 13,207.6672 |
| Core and boundary cells (µm²) | 15,680.0384 | 15,217.0944 |

The inset trough leaves only 3.77 mV below the 0.18 V reset limit.
These are six-word nominal samples at a 5 ps maximum step. A single
dot has dedicated two-pair transmitters. A 2×2 tile also has to fan
its operands out between dots. Multiplying these results by four would
miss that wiring.

## Connect the boundary

The [bench](routed.py) replaces the source waveforms on the
[standalone dot](../compact_rc/dot.py). One ideal root has 303 ps high
and 337 ps low phases with 80 ps linear transitions. A `clkbuf_4` and
two `clkinv_4` stages drive the original routed clock wire. Four more
`clkbuf_4` cells each clock eight low-transparent `dlxtn_1` latches.
A `clkinv_2` followed by a `bufinv_16` drives each extracted operand
wire. Each local data stage drives 2 fF plus the next device or route.

The input checker measures the 10% launch pulse at each transmitter and
the surrounding 10/90% band at its D pin. It requires 20 ps before and
26 ps after that pulse. A second check interpolates the 78 actual
operand changes. A buffered transition can finish more than half a
period after launch, so the checker associates crossings within 320 ps
of `root + 200 ps`. This shifts only the search window. Setup and hold
use the measured transmitter edges and the direct band check examines
every launch, including repeats.

Each SR latch drives its extracted Q wire into 4 fF plus one
`dfxtp_1` D pin (nominally 1.678 fF). This replaces the 6 fF load of
the standalone test. Each DFF output drives 6 fF. The [inset](routed-pins.json)
and [tight](tight-pins.json) pin records show each local clock, D and Q.
Bits 0–6 sample 138.366–138.793 ps and 213.498–213.754 ps after root
`n+3` respectively. Bits 7–9 sample 316.724–317.023 ps and
401.241–401.502 ps after that edge. One read at `n+4` plus 80 ps
(2640 ps after launch) checks all ten bits together.

The same [timing rules](README.md#timing-checks) charge 179 ps of
setup and 38 ps of hold. The [TT Liberty limits](routed-limits.json)
allow up to 40 ps of clock slew and 80 ps of D slew. The 40 ps
clock limit raises the high and low width checks to 236 and 273 ps.
Six useful words include an immediate repeat. Three more clocks hold
the last word to retire those results. The checker requires every
pulse during drain and a quiet tail.

Across nine launches, each benchmark checks 2,754 driver pulses and
4,806 logic-input pulse pairs. On the generated dot, all 64 next
transmitter outputs and all 64 next first-level outputs rise before the
first old pulse reaches a receiver. The minimum leads are 129.086 and
26.075 ps. The inset transmitter lead is 102.736 ps, but the last
first-level output can arrive 12.862 ps after an old receiver pulse.

## Compare drivers and clock loads

The [initial inset circuit](routed-initial.json) used one `clkbuf_4`
per data pin and faster early capture clocks. It returned correct
registered bits but missed the transmitter hold guard by 30.888 ps
and capture setup by 12.834 ps. The two-stage drivers and revised
clock branches at [−163 ps input timing](routed-early.json) met both
guards with only 0.470 ps transmitter margin. Moving the input 20 ps
later gave the inset result above.

A [separate driver fixture](drivers.py) checks eight wire loads from
8 to 110 fF, split evenly around a 150 Ω resistor, with two generated
`surf_tx2` loads at the far end. Each branch sees a 0, 1, 0 sequence.
The test uses the same clock and a data transition centered 165 ps
before its rising edge. A prescribed transmitter pulse crosses 10%
at 402 and 784 ps after the root. The [measurements](drivers.json)
compare an inverter between latch and driver with a `clkinv_4`
ahead of the latch. This swaps the latch transition directions while
preserving the original logical data at the two transmitters.

| Inversion position | Parallel `bufinv_16` drivers | Minimum lead margin (ps) | Minimum trail margin (ps) |
| --- | ---: | ---: | ---: |
| After latch | 1 | −87.5 | 13.5 |
| Before latch | 1 | 7.5 | 7.5 |
| After latch | 2 | −53.0 | 31.5 |
| Before latch | 2 | −25.5 | 34.5 |

The single-driver circuit with inversion before the latch meets these
checks at a 3 ps step. This tests only the two transmitter input pins.
Real rail loading, coupling from neighboring nets, timing-pulse
generation and arithmetic are absent from the fixture.

## Reproduce

From `wave-physical`, run the [offline checks](README.md#reproduce)
to rebuild the interface, validate its cell counts, match the source
route metadata and replay the archived pin measurements. The full
transients require the [inset and tight routes](../compact_route/README.md)
and [ngspice models](../README.md#reproduce).

```sh
suite=surfing/readout
work=build/surfing/readout/local
nice -n 8 python3 -B "$suite/routed.py" "$work/generated" --tight --simulate
nice -n 8 python3 -B "$suite/routed.py" "$work/inset-final" --repaired --simulate
nice -n 8 python3 -B "$suite/routed.py" "$work/inset-early" --early --simulate
nice -n 8 python3 -B "$suite/drivers.py" "$work/loads" --simulate
```

Each run needs a new output directory. Omit `--simulate` to remeasure
its `trace.raw`. To reproduce the initial failure, run
`nice -n 8 python3 -B "$suite/routed.py" "$work/initial" --simulate`.
It writes the results and returns 1. To regenerate the 40 ps clock
constraints, set [`SKY130HD`](../../README.md#map-and-time-the-designs)
and compare the following output against `routed-limits.json`.

```sh
python3 -B - <<'PY'
import json, os
from pathlib import Path
from surfing.sync import limits
print(json.dumps(limits.extract("tt", Path(os.environ["SKY130HD"]), 40), indent=2))
PY
```
