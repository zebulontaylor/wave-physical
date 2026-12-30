# Select the capture clock delay

[`wave_strobe`](wave_strobe.v) takes one clock `clk` and a three-bit
`code`. Connect `launch_clk` to the launch tree and `capture_clk` to the
receiver tree. The rising-edge phase is the arrival of `capture_clk`
minus the arrival of `launch_clk` for the same input edge.

The launch branch has four `clkbuf_1` stages. The capture branch selects
one of eight points along a seven-stage `clkbuf_1` chain. Code 0 selects
the input before the first delay stage. Two levels of inverting
multiplexers restore the original polarity before a final noninverting
multiplexer. Both outputs use `clkbuf_4` drivers. The launch chain
compensates for the selection delay, so code 0 gives a phase near zero.

## Extracted timing

The [standalone layout](results.json) uses 20 cells and 128 µm² before
fillers. The area includes the selector and both drivers. The 40 µm
square core leaves room for the SKY130 HD power grid. OpenRCX supplies one
interconnect model for all three cell libraries. OpenSTA fixes each code
in turn with a 100 ps input transition and 10 fF external load per output.

| Code | TT phase (ps) | FF phase (ps) | SS phase (ps) |
| ---: | ---: | ---: | ---: |
| 0 | 12 | −16 | −17 |
| 1 | 123 | 53 | 424 |
| 2 | 231 | 126 | 957 |
| 3 | 346 | 200 | 1402 |
| 4 | 461 | 277 | 1772 |
| 5 | 576 | 351 | 2220 |
| 6 | 684 | 425 | 2770 |
| 7 | 770 | 478 | 3096 |

In `corners.<tag>.codes[code]`, each `*_rise_ps` or `*_fall_ps` measures
delay from the corresponding edge at `clk`. The output high time grows by
`fall_ps - rise_ps` and the low time shrinks by the same amount. The
capture high time grows by 94–178 ps at TT, 27–90 ps at FF and 437–1278 ps
at SS. The `launch_min_*` and `capture_min_*` fields give the Liberty
pulse limits of a `dfxtp_1` clock pin at the measured output slew.
`min_high_ps` and `min_low_ps` translate both limits to the source clock.
For example, at TT code 0, the capture high time grows by 178 ps.
The receiver needs 249 ps low, so the source needs at least 427 ps low.

The [SDF sums](sdf.json) use the maximum delays of each selected cell and
wire in integer fs. Their pulse floors also require each input pulse to
outlast the propagation delay of its first edge at every stage. The SDF
uses one set of arcs for all selections. Its output edge times differ from
case-specific OpenSTA by up to 3 ps at TT, 7 ps at FF and 45 ps at SS.
The selected mux input can change the downstream slew. At 50% duty,
the largest half-period floor across both checks and all codes is 429 ps
at TT, 218 ps at FF and 2516 ps at SS.

Increasing both output loads to 40 fF changes the measured phase by at
most 2 ps. The launch rise moves from 456 to 521 ps at TT, 297 to 345 ps
at FF and 1519 to 1763 ps at SS. The longest output slews become 134,
100 and 492 ps respectively. Use the [integrated route](integrate/)
to measure the actual clock trees, register pulse widths and timing
windows. The standalone estimates assume equal loads and include no
clock uncertainty or local variation.

## Change the code between bursts

1. Stop accepting inputs. Keep the old clock and code until every
   outstanding result has been captured.
2. Finish the last high pulse and park `clk` low. Wait until both outputs
   and all taps have settled before acknowledging the stop. An unselected
   tap can still carry an edge after the selected output falls.
3. Apply the new code and let the select lines settle before the first
   rising edge. Hold the code constant until the next stop.

The [controller bench](../../wave-array/calibration/strobe/wave_strobe_tb.sv)
checks at least 10 ns from the last source fall to a code change and at
least 20 ns from programming to a start request. The standalone SDF
includes the select wires and both data paths through every mux. Its
static-select models omit the select-to-output arcs. The bench exercises
the stop and restart protocol with the source parked during programming.

## Rebuild

From `wave-physical/`, use the [routing environment](../route/README.md)
and a fresh name under `build/strobe/`.

```sh
python3 -B -m strobe.build example
python3 -B -m strobe.check build/strobe/example/results.json
python3 -B -m strobe.sdf build/strobe/example
python3 -B -m strobe.load build/strobe/example 40
```

The build serializes OpenROAD with `/tmp/wavepipe-physical.lock`. It
preserves the structural cell connections and checks the route, SPEF
annotation and electrical limits. Each corner exports 27 selected-data
and buffer arcs and 36 interconnect paths. The build directory contains
`routed.v`, `routed.spef`, `cells.v`, three SDF files and per-code timing
reports. The `sdf` command writes `sdf.json` beside `results.json`.

The archived checks run without OpenROAD or the libraries.

```sh
python3 -B -m strobe.check
python3 -B -m unittest strobe.test_strobe
```
