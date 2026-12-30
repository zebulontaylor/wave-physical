# Run the tile from its sensor reading

Use one 2×2 tile netlist, one [two-tap sensor](../sensor/delay_sensor_wave.v),
one [RTL controller and bridge](../../wave-array/calibration/README.md) and one
[clock table](../../wave-eda/calibration/README.md) in all three VCS runs.
The corner define selects the two SDF files. The external source model
receives only the request and its two-bit code. The simulation takes a trace
filename and no period argument.

## Prepare and run a trial

Run from `wave-physical` with Python 3.10+ after routing the tile and the
[sensor](../sensor/build.py) and exporting the tile with
[`gate/trial.py --preflight`](../gate/README.md). Use the original
`build/sensor/<name>/gate` and its adjacent `results.json` from the same
sensor build. The following example uses the `tile_cm2700` and `monitor1`
builds. Choose a fresh name for each combined export.

```sh
gate=build/gate/tile_cm2700
sensor=build/sensor/monitor1
route=build/trials/tile_cm2700/route/tiledcompact_wave
python3 -B ../wave-eda/calibration/autotune.py "$route" --gate "$gate" \
  --sensor "$sensor/results.json" > build/table.json
python3 -B closedloop/prepare.py "$gate" "$sensor/gate" build/table.json auto_example
../wave-lab/scripts/cae.sh wave-closedloop auto_example
```

[`prepare.py`](prepare.py) checks both exports, regenerates the table for
comparison and combines the cell models in `build/gate/auto_example/`.
A changed route, sensor report, SDF or directional screen requires a matching
table. Inspect `gate_tb.sv` there for the three code-to-period assignments.
The [CAE launcher](../../wave-lab/README.md#run-vcs-on-cae) prints the run
directory. Expect three passing simulations and three independent pin checks
in `summary.log`.

For `tile_cm3100`, use `--ocv-ppm 50000` to select the fastest presets
that pass the [±5% delay screen](../../wave-eda/variation/README.md).
This option requires a variation report matching the extracted route.
The [controller selected](../../wave-lab/reports/calibration/tile_cm3100/ocv/measured.json)
3100, 2000 and 12500 ps for TT, FF and SS. The delay bounds apply during
preset selection. The integrated bench still annotates the original SDFs.

```sh
gate=build/gate/tile_cm3100
sensor=build/sensor/monitor1
route=build/trials/tile_cm3100/route/tiledcompact_wave
python3 -B ../wave-eda/calibration/autotune.py "$route" --gate "$gate" \
  --sensor "$sensor/results.json" --ocv-ppm 50000 > build/ocv_table.json
python3 -B closedloop/prepare.py "$gate" "$sensor/gate" build/ocv_table.json auto_ocv
../wave-lab/scripts/cae.sh wave-closedloop auto_ocv
```

For [three waves on the compact tile](../../wave-lab/reports/calibration/three/),
generate the table with `--capture-cycles 3 --launch-aware`. The
[three-cycle extension](three/__init__.py) adds one pending bit and
checks the restart at n+3. The staged `capture_cycles.txt` sets the
expected latency for CAE. The source still receives only the request
and its code.

## What the two-cycle bench measures

The controller sends a rising and a falling probe on a 10 ns reference.
The sensor samples its delay chain on the next local clock edge after
launch. The rising reading and the inverted falling reading must agree.
The [measured startup times](../../wave-lab/reports/calibration/tile_cm2700/measured.json)
include the controller's two probes, source lock and clock synchronization.
The [example table](../../wave-lab/reports/calibration/tile_cm2700/table.json)
sets the periods below.

| Scenario | Rising taps | Falling taps | Code | Period | Reset release to first tile edge |
| --- | --- | --- | ---: | ---: | ---: |
| TT | `01` | `10` | 2 | 2800 ps | 341.337 ns |
| FF | `11` | `00` | 1 | 1800 ps | 339.237 ns |
| SS | `00` | `11` | 3 | 10700 ps | 364.687 ns |

The [source model](source.sv.in) waits four reference cycles plus 137 ps
to assert lock. The offset keeps raw clock edges away from reference
edges in this example. The bridge synchronizes the run signal before the
first launch. A falling-edge clock gate passes whole pulses through the last
drain edge. After 10,000 consecutive launches, the bench requests another
measurement. It checks three drain clocks after the last enabled launch,
source release, a fresh lock and four alternating zero and full-scale words
after restart. The consumer always accepts results.

[`check_run.py`](check_run.py) compares each probe's D transitions against
the routed arrival bounds, checks setup and hold at the sensor flops, and
matches their samples to the controller's inputs. It checks all tile pulse
widths, both lock sequences and the selected period. The
[gate checks](../gate/README.md) verify all 64 launch clocks and all 40
receiver pins at their SDF edge times. Launch `i` must reach each D input at
edge `i+2` and its Q output by 90% of the following clock interval.

* `pin_checks.json` records the measured samples, clock events, annotation
  counts, input hashes and per-pin margins for each corner.
* `tt_calibration.log` records the reference inputs (`R`), sensor launch
  (`L`), sensor D transitions (`D`), actual tap captures (`C`), handshakes
  and each gated tile edge (`CLK`). All timestamps are integer fs.
* `tt_stimulus.log`, `tt_bit<i>_events.log` and `tt_q.log` contain the
  driven words, receiver traces and Q transitions. The Q trace continues
  through restart. Replace `tt` with `ff` or `ss` for the other runs.

To repeat the checks from a retrieved run, replace `run.EXAMPLE` below
with the directory printed by the launcher.

```sh
logs=build/vcs/run.EXAMPLE
python3 -B closedloop/check_run.py "$logs" "$logs"
python3 -B -m unittest discover -s closedloop
```

## Limits of the model

The sensor and tile have separate routed clocks and extracted wire delays.
The controller and bridge run as RTL. A verification adapter drives the
probe on the falling reference edge so a zero-delay RTL update cannot
overtake the sensor's routed launch clock. This simulation excludes physical
timing through the controller, the adapter and the external clock source
and gate. The modeled lock delay is an assumption. VCS uses the nominal
period and 50% duty. The table generator accounts for its specified jitter
and drift guards separately. The three libraries establish three discrete
readings. Local variation or drift between measurements could make a
reading select an unsafe period.
