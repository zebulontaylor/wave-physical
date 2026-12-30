# Delay at the carry-save fork

The `a21oi_1` output `_493_/Y` drives a `clkinv_1` and an `xnor2_1` in
the [routed carry-save reduction](../../../wave-lab/reports/dispersion/tree_sta/README.md).
At TT, the earliest fall is 1224.901 ps and the latest rise is 2792.558 ps.
Can a cell at this fork slow the first transition more than the last?

The [TT sweep](arrival.png) shows the effect of changing the drive strength
at 1600 ps. With four assist fingers and 20 fF on the internal node, a
100 ps shift in input arrival from 1500 to 1600 ps moves the output rise
by 21 ps and the fall by 35 ps. For later inputs the slope approaches one.
The early fall sees 439 ps of delay and the late rise sees 161 ps.

| TT circuit | First output (ps) | Last output (ps) | Span (ps) | Lost / runt pulses out of 24 |
| --- | ---: | ---: | ---: | ---: |
| Fixed inverter pair | 1346 | 2916 | 1570 | 0 / 6 |
| 20 fF between inverters | 1528 | 3023 | 1495 | 9 / 3 |
| 10 kΩ, 20 fF | 1639 | 3254 | 1616 | 12 / 6 |
| 20 kΩ, 20 fF | 1794 | 3496 | 1702 | 18 / 0 |
| Low-transparent latch | 1841 | 3119 | 1278 | 12 / 1 |
| Two fingers, 20 fF | 1644 | 2978 | 1334 | 11 / 1 |
| Four fingers, 10 fF | 1548 | 2935 | 1387 | 9 / 1 |
| Four fingers, 20 fF | 1664 | 2953 | 1290 | 10 / 2 |
| Four fingers, 32 fF | 1739 | 2974 | 1235 | 13 / 0 |

The 32 fF version gives the narrowest TT span. It suppresses both polarities
of an early 400 ps pulse. With 20 fF the same rising pulse passes with a
218 ps width and the falling pulse disappears. Moving the 20 fF boost
100 ps earlier widens the span to 1332 ps. Moving it 100 ps later gives
1288 ps. The latch holds early changes until its gate falls. Its latest
TT rise crosses half supply at 3119 ps and reaches 90% at 3207 ps, just
after the next root clock edge. At FF, the 20 kΩ case misses six step
checks. For example, the 1739 ps rise reaches half supply at 2331 ps
but remains below 90% at the 2391 ps end of the scoring interval.

At SS, the latch narrows the fixed pair's 7234 ps span to 5442 ps. The
four-finger versions with 20 and 32 fF reach 6615 and 6423 ps. Neither
version passes a full-swing pulse in the tested 100–800 ps range at SS.

These are cell measurements. The input is an ideal source with prescribed
arrivals. Four assist fingers draw about 10 fF of equivalent input charge
at TT, so changing the load of `_493_` can move those arrivals. The two
fanout branches also have other inputs. See the [fork experiment](../fork/README.md)
for the downstream timing.

## Circuit and stimulus

Every output drives 9.514 fF, the sum of 1.87488 fF from the `csa1` SPEF
net `_181_` and TT Liberty input capacitances of 3.077 and 4.562 fF.
The fixed and RC versions use two inverters with 0.65 µm NMOS and 1 µm
HVT PMOS devices. In the RC cases the resistor lies between the first
inverter and the capacitor at the second inverter's input.

The [assist circuit](assist.spice) uses a 0.42 µm NMOS and 0.64 µm PMOS
for the always-connected inverter. Each parallel tri-state finger has
two series 0.65 µm NMOS devices and two series 1 µm PMOS devices. The
falling clock enables the PMOS stack directly and the NMOS stack through
an inverter. A fixed inverter restores the output. The latch uses the
[HD `dlxtn_1` transistor netlist](../../surfing/compact/launch.py) with
standard 360 nm NFET models for its two special pass devices. All devices
use 0.15 µm channels and estimated 0.29 µm diffusion extensions.

| Corner | Period (ps) | Falling edge (ps) | Rise range (ps) | Fall range (ps) |
| --- | ---: | ---: | ---: | ---: |
| TT, 1.8 V, 25 °C | 3200 | 1600 | 1307–2793 | 1225–2517 |
| FF, 1.95 V, −40 °C | 2000 | 1000 | 844–1739 | 782–1577 |
| SS, 1.4 V, −40 °C | 13000 | 6500 | 4209–11333 | 4221–9239 |

The [sweep](sweep.py) takes the four extrema from each `csa1` corner's
`internal.tsv`. It measures both polarities at all four times, adds points
around the falling edge and alternates early and late changes on consecutive
clocks. The clock and data have 100 ps 20–80% slew. The 100 ps pulse uses
50 ps slew so it reaches full swing. Other pulses are 200, 400 and 800 ps
wide. Each starts at the earliest input, 100 ps before enable or 200 ps
after enable. FF omits the two 800 ps pulses that would overlap the next
clock edge.

The [measurements](arrivals.csv) give 50% crossings, 20–80% slew, 90%
settling time and pulse width in ps. The scoring interval begins halfway
to the first possible arrival and lasts one period. A step must cross
once and settle to within 10% of the intended rail. A pulse must cross
twice, reach 90% of the opposite level and return. Missing crossings count
as lost pulses. A runt crosses twice but misses the 90% threshold.
The input capacitance estimate integrates data-source current over the
scoring interval and divides the absolute charge by supply voltage.

The [summary](summary.csv) uses phase samples within each polarity's
own routed range. `after_root` counts those samples that settle after
the following root edge. `bad_steps` covers the phase, consecutive and
pulse-conditioning transitions. The script leaves the timing columns
empty when any of those checks fail. The full sweep logs 2552 measurements
across 11 circuits and three corners.

## Reproduce

Run from `wave-physical` with Python 3.10+, NumPy 2, Matplotlib and
ngspice 45.2. The script checks the local [primitive models](../../surfing/models.sha256),
[HVT models](../../surfing/reference/models.sha256) and the latch digest.
For a fresh model cache, run this once from `wave-physical`.

```sh
python3 -B -c 'from surfing.reference import hd; from surfing.compact import launch; hd.fetch(); launch.latch()'
```

Run the sweep and regenerate the table and plot.

```sh
python3 -B csa_explore/cell/sweep.py
python3 -B csa_explore/cell/report.py
cmp csa_explore/cell/arrivals.csv build/csa_cells/arrivals.csv
cmp csa_explore/cell/summary.csv build/csa_cells/summary.csv
```

The [manifest](manifest.json) records the input conditions, cell parameters,
simulator version and deck hashes. The runner locks each simulation and
writes its deck, log and transient to `build/csa_cells/<corner>/`. Use
`--corner ss` for a single corner or `--reuse` to rescore the saved traces.
The maximum timestep is 4 ps. At SS, the combined transient failed at a
late data ramp, so the sweep starts the pulse train in a separate transient
under `build/csa_cells/ss_pulses/` with the same initial data value.
