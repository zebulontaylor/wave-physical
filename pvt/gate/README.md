# Test the original two-tap clock presets at additional library points

The [two-tap controller](../../../wave-array/calibration/README.md) requested
3,200 ps at both TT 25 °C 1.80 V and SS −40 °C 1.60 V. Both probes
returned `01` rising and `10` falling. At TT the tile returned all
10,000 products correctly. At SS the first result was unknown. After
eight alternating zero and full-scale launches, bit 8 of launch 8 stored
1 instead of 0. Setting code 2 to 6,800 ps for this SS case restored
the full stream, but exceeds the TT limit of 3,648 ps.

## Read the runs

The [saved cases](results.json) use the same routed `tile_cm3100`,
standalone [sensor](../taps/README.md), RTL controller and
[three presets](../../../wave-lab/reports/calibration/tile_cm3100/table.json).
Only the tile and sensor SDFs change between nominal simulations.
The source sees the request and clock code. Each library point starts
from reset. No simulation changes its delays while running.

| Clock code | Period | Passing streams | First wrong or unknown result |
| --- | ---: | --- | --- |
| 1 | 2,100 ps | FF 1.95 V at −40 °C and 100 °C | FF −40 °C 1.76 V, launch 1 |
| 2 | 3,200 ps | TT 1.80 V at 25 °C and 100 °C, FF −40 °C at 1.56 and 1.65 V | FF 100 °C 1.65 V, launch 143. SS 1.60 V at both temperatures and SS −40 °C 1.76 V, launch 0 |
| 3 | 12,400 ps | SS −40 °C 1.40 V | SS 100 °C 1.40 V and SS −40 °C 1.44 V, launch 1 |

Seven of the 14 in-range points passed the stream and pin checks.
Six passed both those checks and the [static screen](../datapath/README.md).
FF −40 °C 1.65 V passed the finite stream at 3,200 ps, beyond its
3,152 ps hold limit. At FF −40 °C 1.76 V, the digital model requested
code 1, but the [far tap misses its setup guard](../taps/README.md).
At the two below-range SS points, −40 °C at 1.28 and 1.35 V, the rising
probe had not settled at its fifth capture. The controller faulted before
the falling probe and issued no clock request.

In the failed FF 100 °C 1.65 V run, launch 143 drove
`0x7fffffffffffffff`. Pin `d11_180_/D` fell 23.650 ps before capture.
The tile stored `0x83384c3384` instead of `0xc3384c3384`. The other two
manual comparisons changed code 2 to 2,700 ps at this point and code 3 to
10,700 ps at SS −40 °C 1.44 V. All three `retuned` runs used the
[period selected with the library known](../datapath/tile_cm3100.json)
and passed 10,000 launches, drain and four restart words.

In [results.json](results.json), `first_bad_launch` records the zero-based
index, packed input, bit, Q pin, local clock edge and preceding D event.
`observed_word` is the Q bus 0.9 periods after that pin's edge. It is
null when any bit is unknown. For the three unknown first results,
`post_startup_bad_launch` comes from a second simulation of the same
stimulus with Q comparisons starting at launch 8. All three produced
known wrong bits. The original failures remain in the nominal cases.
`regression_exit` and `validation_exit` apply to the entire CAE batch.
A passing case can share a batch with a failing one.

## Reproduce the checks

Run from `wave-physical` with Python 3.10+ and the sibling repositories.

```sh
python3 -B -m unittest discover -s pvt/gate
```

For VCS, regenerate [tile timing](../datapath/README.md#verify-or-regenerate)
and [sensor timing](../taps/README.md#replay-or-measure) first. The
[CAE launcher](../../../wave-lab/README.md#run-vcs-on-cae) prints a fresh
`build/vcs/run.*/` directory. Pick a new name under `build/gate/` for
each trial. This comparison returns nonzero because the SS run fails.

```sh
python3 -B pvt/gate/assemble.py pvt_pair tt_025C_1v80 ss_n40C_1v60
../wave-lab/scripts/cae.sh wave-pvt pvt_pair
```

To observe the later incorrect bit, add `--after-startup` to the
assembly command for a fresh SS-only trial. The following manual
control changes one period in the source model. Expect code 2,
6,800 ps, and a zero exit code.

```sh
python3 -B pvt/gate/assemble.py pvt_control ss_n40C_1v60 --retune 2 6800
../wave-lab/scripts/cae.sh wave-pvt pvt_control
```

Replace the directory names below with the printed run paths.
[The collector](collect.py) rechecks the staged files, annotation logs,
clock history and receiver traces. Include a corresponding nominal
run for each diagnostic. A nonzero simulator exit remains recorded.

```sh
python3 -B pvt/gate/collect.py build/vcs/run.PAIR build/vcs/run.CONTROL > build/pair.json
```

As in the [closed-loop bench](../../closedloop/README.md), VCS uses
maximum propagation delays and a modeled 50% duty clock. The results
exclude physical timing through the RTL control, metastability and
continuous supply or temperature drift.
