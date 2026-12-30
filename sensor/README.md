# Measure delay at two taps

[The monitor](delay_sensor_wave.v) launches `probe` into an open chain and
registers two points along it on every rising edge of a 100 MHz reference.
The first six SKY130 HD `dlygate4sd3_1` cells and two `inv_1` cells drive
`taps[0]`. Another 15 delay cells and two inverters drive `taps[1]`.
The inverters swap edge polarity within each segment to reduce the difference
between rising and falling transit times. Each tap has the original polarity.

At edge `n`, the launch flop captures a change from 0 to 1. A high bit at
`n+1` means that tap has already seen the new value. A falling probe should
produce the complement. The [controller](../../wave-array/calibration/README.md)
checks both directions and full settling, then requests a preset from the
[external clock source](../../wave-eda/calibration/README.md).

| Cell corner | Rising `taps[1:0]` at `n+1` | First new value at near / far tap | Reference periods preserving both indices | Tightest aperture slack |
| --- | --- | --- | --- | ---: |
| FF | `11` | 1 / 1 | ≥ 8,076 ps | 1,924 ps |
| TT | `01` | 1 / 2 | 5,969–11,839 ps | 1,839 ps |
| SS | `00` | 2 / 5 | 8,936–11,013 ps | 3,659 ps |

The [standalone route](results.json) occupies 315 µm² before fillers,
including three flops, the clock tree and a dummy load. OpenRCX supplies one
interconnect model for the three cell libraries. The reference periods in
the table apply only to the monitor at 50% duty. They describe the time
between **sensor** samples. The arithmetic clock uses a separate preset.

## Check the measurement

For each tap and edge direction, let `E` and `L` be the early and late arrival
times at D, measured relative to that tap's propagated launch-cycle clock.
The first capture at index `k` must see the new value and the preceding
capture must still see the old one. At period `T`, with uncertainty `U = 20 ps`,
the [checker](check.py) requires both inequalities.

```text
(k − 1) × T ≤ E − hold − U
      k × T ≥ L + setup + U
```

Each probe drives one transition. This checks the two tightest apertures
even if the first reading needs the old value. For example, the slow far
tap must retain its old level at 40 ns and capture the new level at 50 ns.
Both directions must give the same indices. Leaving the probe unchanged for
eight reference cycles includes one edge to launch and two edges for the
controller to register and inspect the settled taps. The pulse floor includes
both clock polarities at every register.

The three bins describe the measured library points. A shift in flight time
can leave the first reading unchanged while crossing a later aperture. A
larger shift can produce another valid code in both directions. Repeating
the probe catches inconsistent readings but cannot guarantee a safe period
between points, detect drift within a bin or establish metastability rates.

## Rebuild or replay

From `wave-physical`, use Python 3.10+ for the offline checks.

```sh
python3 -B sensor/check.py sensor/results.json
python3 -B -m unittest discover -s sensor
```

For a fresh layout, follow the [routing setup](../route/README.md), then use
an unused build name. The route launcher serializes OpenROAD jobs.

```sh
python3 -B sensor/build.py example_sensor
python3 -B sensor/check.py build/sensor/example_sensor/results.json
```

The build copies the structural netlist directly to `mapped.v` so logic
optimization cannot collapse the delay chain. It verifies the routed
connectivity and register functions, checks SPEF coverage and electrical
limits, and exports gate models and three SDF files under
`build/sensor/example_sensor/gate/`. The [closed-loop bench](../closedloop/source.sv.in)
samples the RTL controller's probe on the falling reference edge for this
standalone layout. A [separate I/O check](io.tcl) with 100 ps input transition
and 3 fF per tap allows a probe change between 652 and 9,898 ps after the
reference edge across all three corners. The 5,000 ps testbench drive is
inside that interval. Gate export uses the same unloaded output convention
as the [arithmetic bench](../gate/README.md).

## Route the controller and sensor together

The [combined top](monitor_control_wave.v) connects the controller's
`probe` flop directly to the launch flop and the sampled taps directly to
the controller's input flops. One placement, clock tree and SPEF cover both
directions. The [combined layout](integrated.json) uses 1,289 µm²,
53 µm² less than the sum of the two standalone layouts. This excludes the
bridge and external clock source. The closed-loop gate run uses the
standalone sensor and RTL control.

```sh
python3 -B sensor/integrated.py example_joint
```

Open `build/sensor/example_joint/integrated.json` for the signal timing and
area. Each corner has nominal results under `0` and an OpenSTA stress test
under `5` with early delays scaled by 0.95 and late delays by 1.05.
The table uses the stress test, 20 ps uncertainty per check, 9,985–10,015 ps
reference periods and a 4,990 ps minimum half-cycle. All measurements are
in ps. The 21 ordinary register endpoints include both interfaces.
The two sensor D pins use the capture indices above.

| Corner | Ordinary setup / hold | Controller to probe setup / hold | Taps to controller setup / hold | Sensor aperture slack |
| --- | ---: | ---: | ---: | ---: |
| FF | 8,916 / 188 | 9,656 / 234 | 9,692 / 188 | 1,544 |
| TT | 8,087 / 307 | 9,493 / 358 | 9,547 / 307 | 1,177 |
| SS | 2,015 / 1,152 | 7,999 / 1,263 | 8,117 / 1,152 | 1,640 |

`sensor.guarded_margin_ps` includes reference variation on every interval.
`tap_bounds_ps` stores the hold limit and setup requirement before uncertainty.
In `route/monitor_control_wave/<corner>/5/`, inspect `probe.rpt` and
`taps.rpt` for slews, capacitances and clock delays. The one-cycle setup
report in `critical.rpt` includes the intentionally late far tap. The sensor
check evaluates its correct capture edge separately.

The [controller timing constraints](../clock/measure.tcl) use a 100 ps input
transition and 3 fF at each external output. The report lists required
`rst` and `recalibrate` setup and hold at the component boundary. Asynchronous
`clk_locked` and `drained` terminate at their respective first synchronizer
stages. Timing includes the second stages and all 50 register pulse checks.
The route supplies no metastability characterization or timing evidence
for the clock source or the tile's separate clock domain.
