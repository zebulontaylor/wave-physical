# Time the four-tap clock controls

The [nine-code controller](results.json) and its
[eleven-code variant](mixed4r_results.json) both meet a 10 ns
reference at the 14 characterized points from 1.40 to 1.95 V.
Both reproduce the corresponding [monitor readings](../monitor/README.md)
with the controller connected. The minimum margin for deciding **which
cycle** first captures a tap is much smaller than the margin for
shipping a registered tap back to the controller.

| Presets | Controller flops | Controller | Monitor | Bridge | Total |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Nine](../../../wave-array/calibration/pvt/README.md) | 38 | 2,185 | 410 | 164 | 2,759 |
| [Eleven](../../../wave-eda/calibration/pvt/mixed4r/tile_r3.json) | 40 | 2,166 | 703 | 164 | 3,033 |

Area is in µm² before fillers. Each total adds three independently
routed blocks including their clock trees. It excludes the arithmetic
block, external clock source, gate and inter-block routing. The
nine-code and eleven-code mapped controllers use 820.79 and 850.82 µm²
of sequential cells, respectively. After logic sizing the controllers
map to 2,078.24 and 2,114.53 µm² before routing.

## Minimum margins over 14 points

The three path columns give setup / hold slack in ps. Code lead is
the time in ps from the last code bit settling to the request. The
final column counts libraries where a tap could miss its expected
capture index under the specified derates.

| Codes | Derate | Controller | Probe to monitor | Taps to controller | Code lead | Tap aperture (ps) | Misses |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 9 | 0 | 782 / 255 | 6,950 / 412 | 8,683 / 116 | 9,617 | 87 | 0 |
| 9 | ±1% | 683 / 252 | 6,910 / 405 | 8,654 / 109 | 9,567 | −314 | 1 |
| 9 | ±5% | 290 / 242 | 6,751 / 375 | 8,537 / 83 | 9,365 | −3,496 | 10 |
| 11 | 0 | 882 / 252 | 7,045 / 402 | 8,623 / 122 | 9,542 | 122 | 0 |
| 11 | ±1% | 798 / 249 | 7,006 / 395 | 8,594 / 115 | 9,491 | −117 | 2 |
| 11 | ±5% | 456 / 239 | 6,850 / 365 | 8,478 / 89 | 9,288 | −4,012 | 13 |

The eleven-code clock table can cover the two tiles under ±5%
**arithmetic data delay** variation. The independently measured
monitor arrival limits are ±0.2148% for the short chain and ±0.6265%
for the mixed chain. The mixed chain misses an aperture at cold
SS 1.44 V and 1.60 V under the ±1% clock and data check. No shared
±5% margin covers sensing, control and computation together.
The minimum slew / load margins are 572.08 ps / 8.25 fF for nine
codes and 406.08 ps / 4.83 fF for eleven. Both pulse checks pass
at every sink on all 14 points.

**Below range**, at SS −40 °C, the nine-code controller misses setup
by 7,132 ps at 1.28 V and 1,610 ps at 1.35 V. The eleven-code
controller misses by 6,798 and 1,434 ps respectively. The nine-code
[direct gate simulation](../closedloop/README.md) with the compact
tile timed out at 1.28 V after 1,001,100 ns with zero captures.
The probe kept toggling without a request or a fault. The controller
stopped as expected at 1.35 V. Neither point has a timed guarantee of
safe rejection. Keep the source disabled outside the characterized
range independently of the decoder.

## Reference clock and monitor interface

[OpenSTA](timing.tcl) checks both transitions for every timed D pin on
each of the [16 libraries](../lib/README.md), using one SPEF per
layout. The shared 10 ns reference allows ±15 ps per cycle, ±10 ps
per half-cycle and 20 ps uncertainty on each check. Both pulse
widths are checked at every register. The [wrapper](pair.v)
connects the probe and all four taps directly. The [SPEF join](connect.py)
keeps both extracted branches of each signal, both clock trees
and the receiving pin loads. It assumes 15 Ω and 1 fF per added
signal connection and no extra skew between reference ports.
The wiring between the blocks still needs layout and extraction.

Each internal controller path uses a single cycle, as do the
outgoing probe and four returned samples. At a [delay-chain tap](../monitor/README.md)
the old value must meet hold at capture `k−1` and the new value
must meet setup at capture `k` for both polarities. Each derate
uses the first `k` that meets both setup checks. A negative aperture
margin measures the hold violation at `k−1` and invalidates the
reading. Under stress, `k` can differ from the nominal index.
The ±1% and ±5% tests
apply OpenSTA early and late derates to clock and data paths.
They differ from shifting only the monitor arrival or only
the arithmetic delay. Each block uses 100 ps input slew and
3 fF external load per remaining output.

The `inputs` records give signed setup and hold requirements
in ps at the block port. Drive `rst` and `recalibrate` on the
falling reference edge and meet reset separately in the raw
clock domain. The code has one cycle to settle before the request.
`code_lead_ps` uses the latest code bit, earliest request and the
guarded cycle. Receiver timing, source lock, and metastability at
the asynchronous `clk_locked`, `drained` and `run` inputs still
need qualification. Only their second synchronizer stages have
register-to-register timing checks.

## Raw clock bridge

The [five-flop bridge](bridge.json) uses the same layout for every
period. The table gives minimum margins in ps over all 14 operating
points at ±5% clock and data derates. Periods and half-periods each
shrink by 5 ps plus 1,000 ppm, rounded up. Each check includes 20 ps
uncertainty. The smallest slew and load margins are 1,082 ps and
15.396 fF. Both lower-voltage controls pass the bridge check at
a parked 10 ns period.

| Period table | Setup | Hold | Pulse | Falling-edge reset | Gate budget |
| --- | ---: | ---: | ---: | ---: | ---: |
| Nine codes, either tile | 1,615 | 217 | 878 | 867 | 527 |
| Eleven codes, either tile | 1,516 | 217 | 829 | 818 | 478 |
| Either binary dot table | 1,416 | 217 | 779 | 768 | 428 |

Gate budget is the shortest high phase minus the later of
`launch_enable` and `drained` at the output port, less 20 ps.
External logic, wiring, setup and clock skew must fit that budget
for the bench's falling-edge gate. The gate and source remain models.

## Check timing and coverage

Run the saved checks from `wave-physical` with Python 3.10+ and the
sibling checkouts. The bridge report recomputes setup, hold, pulse,
falling-edge reset and gate budgets from the measured paths.

```sh
python3 -B -m unittest discover -s pvt/control
python3 -B pvt/control/bridge.py
```

For fresh measurements, configure the [routing tools](../../route/README.md)
and [timing libraries](../lib/README.md). Use fresh trial names. Replace
`tap4b` below with your [short monitor](../monitor/README.md) build.
The last two commands reuse the [bridge flow](../../clock/README.md).

```sh
python3 -B pvt/control/route.py example
python3 -B pvt/control/analyze.py build/pvt/control/example build/pvt/monitor/tap4b
python3 -B pvt/control/export.py build/pvt/control/example
clock/run.sh example
python3 -B pvt/control/bridge.py build/clock/example
```

[Mapping](route.py) flattens the controller at TT and renames it
`pvt_control_wave`. It strengthens shared drivers and wide gates to
control load and slew. Equivalence checks cover the sizing changes
and routed wiring. Each layout must pass the routing and antenna checks.
Inside `build/pvt/control/example`, inspect `tap4b/results.json` for
the connected measurements and `tap4b/<library>/<percent>/` for
`paths.tsv`, `critical.rpt`, `probe.rpt`, `samples.rpt` and the pulse
and electrical reports. The bridge writes `build/pvt/control/bridge.json`.

[Export](export.py) writes a standalone gate netlist, cell models,
[manifest](manifest.json) and 16 SDFs under `gate/` for the
[closed-loop bench](../closedloop/README.md). The
[eleven-code export](mixed4r_manifest.json) uses the same format.
The inverted mux needs opposite select polarities for its two unequal
input combinations.
The export checks both corresponding conditional arcs and compares
all internal register slacks before and after adding SDF conditions.
Separate block SDFs omit the added links and stop at the output drivers.
Use the connected STA for those links and the local setup and hold limits.

For the eleven-code version, generate the exact decoder shared by
the three layouts. Use the [mixed monitor](../monitor/mixed4r.json)
build in place of `mixed4r` if you chose a different name.

```sh
tables=../wave-eda/calibration/pvt/mixed4r
python3 -B ../wave-array/calibration/mixed/check.py "$tables"/*.json --write build/pvt/control/mixed_rtl
python3 -B pvt/control/route.py example11 --rtl build/pvt/control/mixed_rtl
python3 -B pvt/control/analyze.py build/pvt/control/example11 build/pvt/monitor/mixed4r
python3 -B pvt/control/export.py build/pvt/control/example11
python3 -B pvt/control/bridge.py --tables mixed4r/tile_cm3100.json mixed4r/tile_r3.json mixed4r/binary_dot.json
```
