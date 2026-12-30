# Capture shorter terminal pulses

[`surf_rx_sense2`](sense2.spice) uses a 1.20 µm NMOS and a 0.45 µm
PMOS in each rail inverter. Pulling the active-low input of the NAND
latch down faster and releasing it later helps capture a short pulse.
The slower release also puts a lower bound on the gap to the next pulse.
The [original](io.spice) and [intermediate](sense.spice) designs use
0.55/1.10 and 0.95/0.70 µm respectively. All three have 18 devices
and the same [50.048 µm² footprint](../layout/sense2.lef).

Include `and.spice`, `io/io.spice` and `io/sense2.spice` from `surfing/`.
The [clear and data protocol](README.md) is unchanged.

```spice
Xrx one zero clear q vdd surf_rx_sense2
Cq q 0 6f
```

## Test the input aperture

The [slow-corner comparison](aperture.py) replays the [shortest of 40
pulses](ss_pulse.json) measured in a [dot product](../tile/dot4_ss.json).
At 1.4 V and −40 °C, rail `n483` starts rising through half supply at
10,483.605 ps and stays above it for 463.927 ps. Its 20–80% rise takes
116.335 ps and its 80–20% fall takes 54.623 ps. A piecewise-linear
source replays both the active and inactive pin voltages. Stretching or
compressing the high part varies the width while retaining the measured
edges and overshoot. The source fixes the voltage at the receiver pin.
See [the final-gate replay](LOADED.md) for the effect of the receiver
load on the driving gate.

Each trial clears the latch and applies `1010`. The test requires every
transition through 10%, 50% and 90% in order, with no extra crossing.
Contamination starts when the old state first leaves its valid band.
Settlement ends when the new state enters its valid band. Both times
start at the input's rising 50% crossing. Dwell measures the time from
settlement to the next contamination. For `surf_rx_sense2` we also
require both internal active-low inputs to return above 90% before the
next incoming pulse. Recovery starts at the falling 50% input crossing
and ends at the first sample after the last excursion below 90%.

Each schematic and [extracted cell](../layout/sense2.spice) runs with
unshifted threshold voltages and four shifts. Two move all threshold
magnitudes by ±25 mV. Two skew the latch in opposite directions by
applying one sign of `DELVTO` at gates driven by `qb`, `setb` and
`zero`, and the opposite sign at all other gates. The test checks the
readback from every shifted device. These are directed sensitivities.
The shift values have no assigned probability. The original schematic
also runs with ±50 mV skew to probe larger changes.

With −25 mV skew and a 1,800 ps gap, the extracted original misses even
a 464 ps pulse. The intermediate version misses a 370 ps pulse. In the
[slow-corner sweep](aperture.json), the final version passes 120
combinations of schematic or extracted device, five threshold settings,
six widths from 350 to 650 ps and two gaps of 1,200 and 1,800 ps.
Maximum settlement is 759.101 ps, earliest contamination 327.558 ps,
maximum recovery 621.845 ps and shortest dwell 1,193.949 ps. A 300 ps
gap fails the recovery check even at 650 ps width.

## Use one geometry at all three corners

The [second sweep](sense2.py) keeps the same transistor widths across
[all three supply and temperature settings](README.md#check-the-capture-time).
It selects the shortest [observed terminal pulse](terminal.json) at
each corner. TT uses `n475` at 135.388 ps, FF uses `t474` at 80.276 ps,
and SS uses `n483` at 463.927 ps. The [FF run](../tile/dot4_ff.json)
lost two pulses at gate 474. Its 38 observed pulses provide shapes
only. The missing pulses still count as failures. Before stretching
the top, the corresponding 20–80% rise and 80–20% fall durations in ps
are 40.446/27.950, 25.661/23.151 and 116.335/54.623.

For this sweep the source keeps a window from 35% of a pulse width
before the rise until 27% beyond the fall. It resizes the part above
80% and returns to zero 2 ps beyond each end of the window. This
different tail treatment shifts the SS measurements slightly relative
to the first sweep.

The [event limits](sense2.json) apply to the 6 fF load. All times are
in ps. The last three columns give the measured extrema across the two
gaps, both circuit representations and all five threshold settings.

| Corner | Widths | Gaps | Settle limit | Earliest change allowed | Latest settle | Earliest change | Latest recovery |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| TT | 110, 120, 145, 180, 215 | 300, 500 | 250 | 80 | 230.202 | 95.018 | 163.857 |
| FF | 70, 80, 95, 115, 135 | 200, 340 | 170 | 50 | 143.189 | 57.496 | 113.287 |
| SS | 350, 370, 425, 464, 560, 650 | 1200, 1800 | 900 | 250 | 759.866 | 326.323 | 634.288 |

The sweep also tests 3 fF with 25% shorter edges and 9 fF with 25%
longer edges. All 320 points at 3 fF meet the same limits. At 9 fF
the extracted TT version settles as late as 251.871 ps, beyond the
250 ps guard. Each run has an additional short-gap control at the
minimum width, with a gap of 160 ps at TT, 110 ps at FF or 450 ps at
SS. The controls stay outside the event limits. Use the [original
receiver limits](README.md#use-the-receiver-limits) for `surf_rx`.

## Reproduce

From `wave-physical` with [ngspice and the pinned SKY130 models](../README.md#reproduce),
run the receiver sweeps.

```sh
python3 -B surfing/io/aperture.py
cmp surfing/io/aperture.json build/surfing/io/aperture/results.json
python3 -B surfing/io/sense2.py
cmp surfing/io/sense2.json build/surfing/io/sense2/results.json
```

The checked-in pulse samples make the receiver tests independent of the
full dot-product run. Add `--extract` to compare them with the source
`trace.raw` files when those transients are present. The slow-corner
comparison keeps each raw trace for `--remeasure`. The all-corner test
keeps each deck, log and result and reuses one trace file per corner.
