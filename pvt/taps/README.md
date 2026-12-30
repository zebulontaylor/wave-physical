# Resolve the sensor readings at each library point

The [two taps](../../sensor/README.md) give the same `01` rising and
`10` falling readings at TT 25 °C 1.80 V and SS −40 °C 1.76 V. The
[controller](../../../wave-array/calibration/README.md) requests code 2
in both cases. The [routed tile](../datapath/tile_cm3100.json) admits
2,900–3,600 ps on the 100 ps grid at the first point and 4,500–5,200 ps at
the second. No period for code 2 can cover both.

Checking all five captures at 10 ns still leaves these points
indistinguishable. Both directions reach the near tap at capture 1 and the
far tap at capture 2. An extra check of the second capture would separate
SS −40 °C 1.60 V, where the far tap first changes at capture 3.

## Read the timing checks

[The results](results.json) use the standalone sensor and the same SPEF at
each of the [16 cell corners](../lib/README.md). For each polarity and tap,
`tap_bounds_ps` contains the early D arrival minus signed hold and the late
D arrival plus setup. At sensor edge `k` after launch, the old value has
margin `early − hold − 20 − k × 10015` ps. The new value has margin
`k × 9985 − late − setup − 20` ps. The reference can vary by 15 ps per
period and 10 ps per half-cycle. The pulse check allows a 4,990 ps half-cycle.

* `first_margin_ps` takes the better of old and new at edge 1, then the
  worst margin across both taps and directions. A negative value leaves a
  sample unresolved. At FF −40 °C 1.76 V, propagation alone predicts
  `11` and `00`. The far tap misses guarded setup by 10 ps rising and
  66 ps falling. Its old level also misses hold, so neither request nor
  fault is guaranteed.
* `interior_margin_ps` checks edges 2–4 the same way. The controller
  ignores these samples. A negative margin here would still indicate a
  physical aperture risk.
* `settled_margin_ps` requires the new level at edge 5. When the old
  level is certain, the RTL faults. Both below-range SS points at
  −40 °C fail the rising settling check. Each polarity describes an
  independent probe, even when a fault prevents the falling check.

The decision assumes a settled low level at startup, an idle tile and an
unlocked source. A request requires a valid rising code, complementary
falling bits and two settled readings. `integrated` repeats the calculation
on the [joint route](../../sensor/README.md#route-the-controller-and-sensor-together)
at nominal delays (`0`) and ±5% early/late derates (`5`). Its 21 ordinary
register endpoints include the two interfaces. At 1.28 V the controller
itself misses setup by 3,177 ps nominally, so the RTL fault prediction
cannot establish safe hardware behavior there.

## Replay or measure

Run the saved checks from `wave-physical` with Python 3.10+.

```sh
python3 -B pvt/taps/check.py
python3 -B -m unittest discover -s pvt/taps
```

To repeat STA, [fetch the libraries](../lib/README.md), set `SKY130HD` to
the original OpenROAD library directory and use OpenSTA 2.7.0. The default
[sensor builds](../../sensor/README.md#rebuild-or-replay) are
`build/sensor/monitor1` and `build/sensor/joint1`. Use `--monitor` and
`--combined` to point to identical builds elsewhere.

```sh
python3 -B pvt/taps/measure.py
cmp pvt/taps/results.json build/pvt/taps/results.json
```

The measurement verifies the original three libraries first. Their upstream
counterparts must reproduce the sensor timing, pulse checks, I/O budgets and
SDFs. Inspect `build/pvt/taps/route/<corner>/paths.tsv` for the standalone
path delays and `joint/<corner>/<derate>/paths.tsv` for the integrated
slacks. The `gate/` subdirectory contains propagation-only SDFs and models
for the standalone sensor. These checks do not model metastability.
