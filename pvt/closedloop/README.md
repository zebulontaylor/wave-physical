# Select the clock from four measured tap histories

The [original two-tap controller](../gate/README.md) requested 3,200 ps
for both TT 25 °C 1.80 V and SS −40 °C 1.60 V. On the same routed
`tile_cm3100`, the [four-tap controller](../../../wave-array/calibration/pvt/README.md)
distinguishes these points. The table shows the nine-code controller
in RTL with a routed monitor and datapath.

| Cell library | First capture at taps 0–3 | Code | Tile period | Binary dot period |
| --- | --- | ---: | ---: | ---: |
| TT 25 °C 1.80 V | 1, 1, 2, 2 | 3 | 3,000 ps | 2,800 ps |
| SS −40 °C 1.60 V | 2, 2, 3, 3 | 6 | 6,700 ps | 6,000 ps |
| SS −40 °C 1.35 V | 4, 5, 5, 6 | No request | Stopped | Stopped |
| SS −40 °C 1.28 V | 6, 7, 8, 9 | No request | Stopped | Stopped |

The [tile](results.json), [binary dot](binary_dot.json) and [smaller
tile](tile_r3.json) runs use the same controller RTL and routed monitor.
The clock source maps a four-bit code to a period using the preset table
for the connected datapath. Each [Liberty point](../lib/README.md) starts
from reset. Only the SDF files change between points. The bench supplies
no period or library identity to the controller or clock source.

At each of 14 in-range points, the bench checks 10,000 consecutive
launches, a drain, a second measurement and four more launches.
On receiver edge `n`, the correct result belongs to launch `n−2`.
The alternative prediction for `n−1` disagrees on 9,920 of 9,998
overlapping tile comparisons and 9,034 binary comparisons.

The [additional tests](challenges.sv.in) drive separate RTL controllers
with an unused signature, a polarity mismatch, a changed second pair,
one unknown bit and a tap that reverts. One valid control must request
its expected code while all five malformed cases must fault.

The smaller `tile_r3` deliberately delays the launch clock. The bench
drives each new input half a period after receiver bit 0's edge.
The launch checks include the skew of every launch leaf relative to
that receiver. The smallest guarded hold margin is 297.235 ps at FF
−40 °C 1.95 V. In [the report](tile_r3.json), `launch` records the skew
range and remaining input setup and hold margins in femtoseconds.

## Route the controller

With the routed nine-code controller, both [`tile_cm3100`](routed_tile_cm3100.json)
and [`tile_r3`](routed_tile_r3.json) matched the RTL controller at all
14 qualified points. The offline check compares the measured tap
indices, codes, periods, launch margins, receive counts and wrong-index
counts. Elapsed time from reset release to the first datapath clock
edge includes the modeled lock interval and synchronization.

| Datapath | RTL controller | Routed controller |
| --- | ---: | ---: |
| `tile_cm3100` | 770.287–794.687 ns | 770.775–796.976 ns |
| `tile_r3` | 770.287–797.287 ns | 770.775–799.576 ns |

## Select the shortest jointly legal periods

The [mixed monitor](../monitor/mixed4r.json) distinguishes eleven
histories. For `tile_r3` the [fastest table](../../../wave-eda/calibration/pvt/mixed4r/tile_r3_fastest.json)
uses the lowest 100 ps grid point that passes every timing check for
each history. Its [decoder](../../../wave-array/calibration/mixed/README.md)
separates the two temperatures at SS 1.60 V. The `3333` reading at
100 °C selects 5,800 ps. At −40 °C, `3334` selects 6,800 ps.

The [routed run](mixed4r/tile_r3_fastest.json) passed all 14 qualified
points. The first datapath edge arrived 770.617–798.247 ns after reset
release. The smallest guarded input hold margin at nominal delay was
248.235 ps.

The [timing analysis](../../../wave-eda/variation/pvt/README.md#compare-the-registered-tile-on-the-same-readings)
allows ±5% arithmetic delay variation, launch-bank movement of ±5% of
the largest launch offset and 20 ps differential skew. This leaves
4.827 ps of setup margin at SS −40 °C 1.76 V. The VCS runs use the
selected periods with nominal SDF delays at each library point.

The [sensor's independent delay tolerance](../control/README.md#minimum-margins-over-14-points)
is ±0.6265%. A ±1% derate of clocks and data already misses two tap
apertures. The ±5% arithmetic result cannot be applied to the whole system.

## Outside the operating range

Both below-range readings raised `fault` without a request or clock
pulse in the RTL runs. The routed nine-code controller on
`tile_cm3100` raised `fault` at SS −40 °C 1.35 V. **At 1.28 V it
stalled.** The probe toggled 7,700 times over 100,110 reference edges.
The monitor kept reporting 6, 7, 8, 9. The controller issued neither
a request nor a fault before the 1,001,100 ns timeout.

The routed controller [misses setup](../control/README.md) at both
voltages. A system must keep the source disabled outside the qualified
range independently of this controller. Even if timing holds, an
uncharacterized point can produce an accepted signature.

## Timing assumptions

The monitor uses a 10 ns reference. Training includes an initial low
level and two rising and falling pairs. With RTL control, the request
rises 685 ns after reset release. The source asserts lock after another
40.137 ns. The bridge keeps clocking through the three drain cycles
after the last enabled launch.

In the RTL runs a falling-edge adapter prevents the zero-delay probe
from overtaking its launch clock. With `--control`, the routed probe
flop drives the monitor directly. The bench logs each controller
sample at its local clock edge. All three layouts use separate SDFs.
The [connected timing check](../control/README.md#reference-clock-and-monitor-interface)
adds receiving pin loads and estimates the wire between the two blocks.

The bridge runs as RTL. The source and clock gate are models. The
[bridge timing check](../control/README.md#raw-clock-bridge) gives the
budget for external logic, wiring, setup and skew at the falling-edge
gate. The [static timing grids](../datapath/README.md)
account for duration error. VCS applies nominal 50% duty clocks and
one extracted RC network per layout. A restart remeasures the same
fixed SDFs.

## Reproduce the runs

From `wave-physical`, check the saved measurements and exercise the
trace checker without CAE.

```sh
python3 -B pvt/closedloop/check.py --saved
python3 -B -m unittest discover -s pvt/closedloop
```

For fresh VCS runs, rebuild the [datapath timing](../datapath/README.md#verify-or-regenerate)
and [monitor](../monitor/README.md) first. Substitute your monitor
directory for `tap4b`. Choose a fresh name under `build/gate/` for each
trial. The [builder](build.py) regenerates the preset selection and checks
it against the RTL and the annotated layouts before staging.

```sh
monitor=build/pvt/monitor/tap4b
python3 -B pvt/closedloop/build.py fourtap_tile "$monitor"
../wave-lab/scripts/cae.sh wave-pvt fourtap_tile
python3 -B pvt/closedloop/build.py fourtap_binary "$monitor" \
  --table ../wave-eda/calibration/pvt/binary_dot.json
../wave-lab/scripts/cae.sh wave-pvt fourtap_binary
python3 -B pvt/closedloop/build.py fourtap_r3 "$monitor" \
  --table ../wave-eda/calibration/pvt/tile_r3.json
../wave-lab/scripts/cae.sh wave-pvt fourtap_r3
```

To include [routed controller delays](../control/README.md#check-timing-and-coverage),
use the matching gate export. This example selects all 14 qualified
points. Omitting `--in-range` includes the two low-voltage controls.

```sh
python3 -B pvt/closedloop/build.py direct_r3 "$monitor" --in-range \
  --table ../wave-eda/calibration/pvt/tile_r3.json \
  --control build/pvt/control/tap4c/gate
../wave-lab/scripts/cae.sh wave-pvt direct_r3
```

For the eleven-code run, substitute the matching monitor and
controller builds below. The bridge check recomputes the external
gate budget at these periods. With ±5% bridge derates the minimum
remaining budget is 478 ps.

```sh
python3 -B pvt/control/bridge.py --tables mixed4r/tile_r3_fastest.json
python3 -B pvt/closedloop/build.py fastest_r3 build/pvt/monitor/mixed4r --in-range \
  --table ../wave-eda/calibration/pvt/mixed4r/tile_r3_fastest.json \
  --control build/pvt/control/mixed4r/gate
../wave-lab/scripts/cae.sh wave-pvt fastest_r3
```

The [CAE launcher](../../../wave-lab/README.md#run-vcs-on-cae) saves
`summary.log`, `pin_checks.json`, the staged files and all per-point
logs in the printed run directory. In `ss_n40C_1v60_calibration.log`,
follow the reference readings (`R`), probe launches (`L`), tap D events
(`D`) and local captures (`C`) through both requests. A routed controller
adds its own sample events (`S`). The
[checker](check.py) compares these events to SDF clock insertion and
the setup and hold bounds, then verifies every enabled launch and
receiver bit with the [stream checker](../../gate/README.md).
Replace `run.EXAMPLE` below with the retrieved run to recheck those logs
or print a compact report for a full sweep.

```sh
python3 -B pvt/closedloop/check.py --logs build/vcs/run.EXAMPLE
python3 -B pvt/closedloop/check.py --collect build/vcs/run.EXAMPLE > build/fourtap.json
```

The full routed `tile_cm3100` sweep returned regression code 3 and
validation code 1. `--collect` rejects that run. To reproduce its
report, use `--collect-stall` on those logs. This checks the 14
qualified points, the 1.35 V stop and the exact timeout trace at
1.28 V. The report keeps both low-voltage records under `excluded`
and preserves the two nonzero exit codes.

The eleven-code run returned VCS code 0 and initial validation code 1.
At FF −40 °C 1.76 V, tap 1 rose after 8,915,002 fs relative to its
capture clock. The STA report rounded its upper bound to 8,915 ps.
The [SDF checker](control.py) sums the 92 separately rounded arcs
on the launch, data and capture paths and obtains exactly 8,915,002 fs.
It requires exact agreement with every measured transition and limits
the difference from STA to half a femtosecond per SDF arc. The setup
and hold checks use the observed times.

From `wave-physical`, replay the original traces and preserve
`pin_checks.json` alongside `pin_replay.json`. The compact report
records both hashes. The other 13 pin reports must be unchanged.

```sh
python3 -B pvt/closedloop/check.py --collect-replay build/vcs/run.mPBRcj7s > build/replay.json
```
