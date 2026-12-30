# Measure two-cycle clock windows across PVT

The [compact tile](tile_cm3100.json), [tile with delayed launch](tile_r3.json)
and [balanced binary dot](binary_dot.json) each have a separate set of
legal periods at every [SKY130 HD operating
point](../lib/README.md). Use `corners[name].grid_ps` to test a proposed
clock setting. Each name identifies a characterized library. The two
low-voltage SS points carry `in_range: false`.

For example, at SS, −40 °C and 1.60 V, `tile_cm3100` has a nominal window
of 6,256–7,292 ps. The guarded grid spans 6,300–7,200 ps. At 6,800 ps
the source can vary by 12 ps per cycle. Two short cycles leave
`2 × 6788 − 12511 = 1065` ps of setup slack. One long cycle leaves
`7292 − 6812 = 480` ps before the next launch can violate hold.
The [three-preset table](../../../wave-lab/reports/calibration/tile_cm3100/table.json)
has no setting in that grid.

## Read the bounds

Every row uses one launch per clock, zero capture phase, 20 ps uncertainty
per check and 20 ps internal separation guard. The [timing solver](../../../wave-eda/timing/README.md)
uses signed library requirements paired with their data transitions.
The [clock sweep](grid.py) tests each 100 ps step through 25,600 ps,
with a duration error of 5 ps plus 1,000 ppm rounded up. It budgets
full and half cycles separately.

| Field | Constraint |
| --- | --- |
| `setup_ps` | Minimum total time across two short cycles |
| `max_period_ps` | Longest single cycle allowed by next-wave hold |
| `internal_ps` | Minimum short cycle for separation at every mapped output |
| `pulse_min_period_ps` | Twice the shortest half-cycle must meet this bound at 50% duty |
| `directional_min_period_ps` | First integer ps strictly above the [cancellation threshold](../../gate/inertial/README.md) plus uncertainty |
| `launch_setup_fs`, `launch_hold_fs` | Required times before and after each [launch edge](../../gate/launch.py), including relative clock insertion and input wire delay |
| `min_period_ps` | Largest nominal lower bound from setup, internal separation and both pulse screens |
| `grid_ps`, `margins_fs` | Accepted periods and their remaining margins in matching order |
| `period_ps` | Period with the largest margin, preferring the shorter period on ties |
| `limiting` | Pin and transition or branch determining each bound |

The bench drives inputs half a cycle after receiver bit zero's edge.
Both launch slacks must be positive. Launch hold uses the shortest
half-cycle. Launch setup uses that same duration less a full-cycle error.
The score is the smallest of the period reserves and the two launch slacks.
The best period assumes the library is known. The [sensor reading](../taps/README.md)
can select a different setting. This screen varies cell timing at fixed extracted RC.
It excludes local derates, analog pulse behavior and interpolation.

The [`tile_r3` route](../../../wave-lab/reports/calibration/robust/validation/README.md)
adds three clock buffers before the launch bank. A later launch edge
gives the inputs more setup time and less hold time. The resulting
`launch_setup_fs` can be negative after subtracting the clock offset.
The nominal sweep picks the interior setting. The separate ±5% study
uses the fastest passing code. At those three codes, the checker
recomputes the input slacks with 20 ps additional skew and 5% of the
longest input wire delay deducted from both slacks.

## Verify or regenerate

Run from `wave-physical` with Python 3.10+ and the sibling repositories.
The offline checks recompute grids from the saved constraints and verify
the three reference timing and SDF hashes against the archived reports.

```sh
python3 -B pvt/datapath/measure.py --check
python3 -B -m unittest discover -s pvt/datapath
```

To remeasure, set `SKY130HD` and `GPURTL` as in the [lab setup](../../../wave-lab/README.md#rebuild-the-arithmetic-experiment).
Use OpenSTA 2.7.0 on `PATH` and the archived layouts' local route directories.

```sh
python3 -B pvt/lib/fetch.py
nice -n 1 python3 -B pvt/datapath/measure.py
```

The default route path comes from each design's gate manifest. To use
a re-extracted [tile](../../../wave-lab/README.md#calibrated-tile)
or [binary dot](../../../wave-lab/examples/binary_dot/README.md#rebuild-the-example),
pass `--design tile_cm3100`, `--design tile_r3` or `--design binary_dot` with
`--route /path/to/route/top`. The directory must contain the same
`routed.v` and `routed.spef`. Only the quoted SPEF `*DATE` value may
differ on a re-extraction. The script then records the new file hash
under `routed.spef` and the original under `archived.spef`.
Both STA runs read the extraction unchanged.

[Measurement](measure.py) checks parasitic coverage, slew, capacitance,
fanout and high and low clock widths. The second STA run tags conditional
arcs for gate simulation and must reproduce every untagged endpoint path.
The three OpenROAD controls and their upstream counterparts must match
the archived timing rows, pulse limits, SDFs and presets.

Look for the new reports under `build/pvt/datapath/<design>.json` and
the individual `timing.json`, `raw.sdf`, `gate.sdf`, `annotation.json`
and OpenSTA logs in `build/pvt/datapath/<design>/<corner>/`.
The top-level `sha256` fields identify the reference inputs, including the
original three-corner timing report. Each row gives its own library,
single-corner timing, raw SDF and propagation SDF hashes.
