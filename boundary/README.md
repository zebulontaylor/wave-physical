# Time the shared result FIFO

Both 2×2 tiles return a registered result two clocks after accepting a
request. The [ready/valid boundary](../../wave-array/elastic/README.md)
samples that result on the following edge. This experiment places the same
40-bit, five-word FIFO and its credit and pointer logic once. Each tile
keeps its own routed netlist, wires and clock tree.

The [standalone route](results.json) has 200 enabled FIFO bits and 18
control registers. Its 8,484.39 µm² mapped area includes four buffers on
each of the five word enables and three read selects. Each buffer serves
ten bits. Clock-tree synthesis and routing bring the area before fillers
to **8,712 µm²** on a nominal 220 µm square core. The router reports zero
antenna and detailed routing violations. Adding this boundary to the
measured cell areas gives 19,896 µm² for `tile_r3` and 19,165 µm² for
`compact_cut15`. These sums exclude the clock source, calibration,
external tags and wiring between the two blocks.

## Internal timing

Each number is in ps. The first two columns give the minimum period for
the internal register paths and 50% duty clock pulse widths. Hold slack
and registered output arrival use ±5% early and late delay shifts. One
20 ps uncertainty is included in each setup, hold and pulse check.

| SKY130 HD | Nominal period | ±5% period | Hold slack | Latest data output at 3 fF |
| --- | ---: | ---: | ---: | ---: |
| TT | 1,844 | 1,933 | 416 | 2,473 |
| FF | 1,180 | 1,237 | 263 | 1,565 |
| SS | 8,502 | 9,094 | 1,584 | 10,463 |

The limiting setup paths start at `queued[1]` (`_455_`). They end at
`queued[2]` (`_456_`) for TT and FF and `reserved[2]` (`_453_`) for SS.
The 218 one-cycle endpoints include all 200 FIFO enables. The separate
input checks cover the 200 FIFO data pins. All corners use the same
extracted SPEF and propagated clocks. The synthetic ±5% variation applies
OpenSTA early and late derates to data and clock delays.

The FIFO can accept one request per clock when the downstream side stays
ready. The internal period assumes the surrounding system meets the input
apertures. The consumer must budget the output arrival plus interconnect,
setup and skew before the next edge. The standalone run uses 100 ps input
transitions, including the clock, and 3 fF per output. Its output times
cover register-to-port paths. Combinational responses to external inputs,
including reset and the launch indication, require separate timing in the
surrounding system.

## Connect the result pins

The [interface replay](interface.json) applies the load of each
`result[i]` net to its corresponding `sums[i]` tile output. This includes
the FIFO input's wire capacitance and five enabled-flop data pins, with
separate rise and fall capacitances. OpenSTA then times the tile's
capturing clock path, clock-to-Q and routed output wire. The measured
rise and fall transitions at that output replace the FIFO input slew,
separately for early and late timing. The FIFO timing uses its extracted
input routes. Its load is lumped at the tile port for the driver calculation.

For period `P`, the new result may arrive between `hold_ps` and
`P - setup_ps` relative to the rising edge at the FIFO clock port.
A negative setup value is possible because the FIFO clock tree delays
the sampling edge. The budget below takes the earliest result against
the largest hold requirement for each bit and the latest result against
the largest setup requirement. It then takes the worst bit.

| ±5% with 20 ps uncertainty | Wave hold slack | Registered hold slack | Wave setup period floor | Registered setup period floor |
| --- | ---: | ---: | ---: | ---: |
| TT | 161 | 373 | 661 | 894 |
| FF | 71 | 209 | 435 | 591 |
| SS | 594 | 1,531 | 2,963 | 3,990 |

These values assume aligned clock roots and zero additional wire between
the ports. For example, 20 ps of additional differential skew leaves
51 ps on the tightest hold path, wave bit 35 at FF. An integrated route
can change both output load and slew. Retest the port timing with its
actual wiring. A separate test is needed for operand launch timing.

## Reproduce

From `wave-physical`, use the [routing environment](../route/README.md)
and a fresh build name. The first command runs Yosys, OpenROAD under the
shared lock and OpenSTA. The second requires the `tile_r3` and
`compact_cut15` builds under `build/trials/`. Use `--tile-r3 PATH` and
`--compact-cut15 PATH` to specify alternate trial directories containing
the same tops.

```sh
python3 -B boundary/run.py k2
python3 -B boundary/interface.py build/boundary/k2
python3 -B -m unittest discover -s boundary
```

The run writes `build/boundary/k2/results.json`. To repeat only the
standalone analysis, use `python3 -B boundary/report.py build/boundary/k2`.
Check `route/boundary_wave/<corner>/<derate>/critical.rpt` for the
longest internal path, `result.rpt` for the aperture and
`result_loads.rpt` for the receiver loads. Zero external delay in
`result.rpt` measures the input requirement, so a negative hold slack
means the external source must wait before changing that input.
The replay adds `interface.json` and the [input hashes](interface_sources.json).
The raw paths are in `interface/<trial>/{tile,boundary}/<corner>/<derate>/`.
