# Probe the two-tap sensor in ngspice

At TT and 25 °C the [schematic cell models](../../surfing/reference/README.md#model-the-cells-and-wires)
give different requests at 1.60 V and 1.80 V. At 1.60 V the far tap
changes on capture 2, after the controller's first reading. At 1.80 V
both taps change on capture 1. The requests are codes 2 and 1, or
3,200 and 2,100 ps in the [compact wave table](../../../wave-lab/reports/calibration/tile_cm3100/table.json).
These are sensor observations. They do not tell us which period the tile can use.

## Compare matched operating points

The [27 measurements](results.csv) vary supply and temperature separately
within three discrete process models. All use the same standalone
[monitor layout](../../sensor/README.md), reference period and cell netlists.
The table compares 50% far-tap D arrivals in ps, rising then falling.
The [Liberty values](../taps/results.json) are late arrivals rounded up.
Code 1 selects the shortest preset, 2 the middle one and 3 the longest.

| Process | °C | V | Schematic D | Liberty D | Schematic / Liberty code |
| --- | ---: | ---: | ---: | ---: | ---: |
| FF | −40 | 1.95 | 6174 / 6186 | 7984 / 7990 | 1 / 1 |
| TT | 25 | 1.80 | 9007 / 8992 | 11841 / 11814 | 1 / 2 |
| SS | −40 | 1.40 | 35921 / 35510 | 44368 / 43901 | 3 / 3 |
| SS | −40 | 1.60 | 17903 / 17730 | 23180 / 22996 | 2 / 2 |
| SS | 100 | 1.40 | 27554 / 27284 | 35344 / 35068 | 2 / 3 |

At the two cold SS voltages the far tap changes one capture earlier in the
schematic model. The [controller](../../../wave-array/calibration/wave_clock.sv)
checks captures 1 and 5, so that change leaves both requests intact.
Heating SS at 1.40 V from −40 to 100 °C changes the schematic near
arrivals from 11,227 / 10,911 ps to 8,563 / 8,401 ps. Crossing capture
1 changes the request. Liberty keeps code 3 at both temperatures.

The schematic and Liberty requests agree at seven of the 13 points
with a definite [guarded Liberty decision](../taps/README.md). They
differ at both TT points, both FF points at 1.65 V, SS at 1.44 V
and hot SS at 1.40 V. The remaining in-range library point,
FF at −40 °C and 1.76 V, has an unresolved Liberty sample.
See the [cell extraction comparison](../cellrc/README.md) for the effect
of adding internal parasitics. Keep each model's sensor and data timing
together when interpreting the [tile results](../datapath/README.md).

## Locate changes in the request

The grid brackets three changes in the schematic model. Each row gives
the neighboring measured supplies with different codes. Both directions
agree at every grid point and all fifth captures settle. The samples
cannot locate an exact threshold or exclude disagreement between points.

| Process | °C | Lower supply and code | Higher supply and code | Tap changing at capture 1 |
| --- | ---: | --- | --- | --- |
| FF | −40 | 1.56 V, code 2 | 1.65 V, code 1 | Far |
| TT | 25 | 1.70 V, code 2 | 1.80 V, code 1 | Far |
| SS | −40 | 1.40 V, code 3 | 1.44 V, code 2 | Near |

At TT the same two codes persist across −40, 0, 25, 60 and 100 °C
at 1.60 V and 1.80 V respectively. The far rising delay decreases
from 12,938 to 12,046 ps as the temperature rises at 1.60 V. At 1.80 V
it increases from 8,812 to 9,279 ps. A [repeat at TT, 25 °C and 1.80 V](refine.csv)
halves the maximum step from 40 to 20 ps. The far arrivals move by
less than 9 ps and the request stays at code 1.

## Read the waveforms

[The deck generator](monitor.py) checks the original routed Verilog and SPEF
hashes against the [sensor archive](../../sensor/results.json). It retains
the three clock buffers, dummy clock load, three flops, 21 delay cells
and four inverters. Each SPEF net drives its total capacitance to ground.
Each output also drives 3 fF. Both ideal sources have 100 ps ramps.

The reference rises every 10 ns with 50% duty. A low, high and low probe
each occupy eight cycles. The probe changes on a falling edge, and its
flop launches on the next rising edge. For each tap and direction,
`*_ps` in the grid measures the 50% D crossing from the local clock's
50% rising crossing in the launch cycle. The index `*_k` identifies the
local rising edge before the Q transition. At each following controller
edge, both samples bracketing the root clock must be below 10% or above
90% of supply to read a definite bit. The [saved events](events.json)
retain the six Q reads per tap and direction, with times in ps.

The CSV pairs are far bit first. A request needs a low initial reading,
a valid rising pair at capture 1, its complement on the falling probe,
and `11` then `00` at capture 5. A rejected pair has `clk_code=0` in
the CSV. This marks no request, regardless of the code held inside the
controller. The decoder assumes the tile is idle and the clock source
unlocked. The transient drives both polarities even if the first would
stop the protocol.

For each observed index `k`, `d_guard_ps` uses the smaller of two distances
and reports the worst over both taps and both directions.

* Measure from local clock `k−1` to the start of D's 10–90% transition.
  Subtract `20 + 15 × (k−1)` ps.
* Measure from the end of that transition to local clock `k`.
  Subtract `20 + 15 × k` ps.

The deductions apply the [sensor uncertainty and reference period error](../../sensor/check.py)
to the measured trace. A negative value flags an overlap with that guard.
The far falling transition at TT, 25 °C and 1.40 V misses this check
by 187 ps at capture 2. At SS, −40 °C and 1.44 V it misses by 140 ps at
capture 3. Neither capture participates in the controller's decision.
The distances omit flop setup and hold and cannot certify capture.
`max_q_settle_ps` gives the longest time from capture to Q reaching its
new rail. `min_q_spare_ps` gives the shortest time from that rail crossing
to the next root rising edge. The controller itself is outside the deck.

The [HD converter](../../surfing/reference/hd.py) uses zero mismatch,
estimated source and drain junctions and ordinary NFETs for the special
pass devices in the flops. The schematic cells omit internal routing.
Lumped loads omit wire resistance and neighbor-dependent coupling.
These deterministic runs do not measure metastability rates or cover
supply noise, reference jitter or temperature drift during a probe.

## Check or repeat the sweep

From `wave-physical`, use Python 3.10+ to replay the CSV calculations
from the archived events and exercise the rail, decoding and guard checks.

```sh
python3 -B pvt/analog/monitor.py check
python3 -B -m unittest discover -s pvt/analog
```

For a new run, use ngspice with KLU and the original
`build/sensor/monitor1/route/delay_sensor_wave` layout. The first call
fetches the pinned models and the [matching inverter](https://github.com/fossi-foundation/skywater-pdk-libs-sky130_fd_sc_hd/blob/9cb2d7cb8ed4619094263614039a61b6b2d22a88/cells/inv/sky130_fd_sc_hd__inv_1.spice).
Choose an unused build name.

```sh
nice -n 10 python3 -B pvt/analog/monitor.py run example
```

Inspect `build/pvt/analog/example/` for the CSVs and event records.
Each `<process>/<temperature>_<mV>_<step>` directory contains the deck,
ngspice log and raw trace. The step is the maximum timestep in ps.
