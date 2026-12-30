# Read the Hamming stream without a clock gate

Drive both `small_hd_wave` and [the bridge](bridge_fast_wave.sv) with the
same raw clock. Let the datapath advance on every pulse, including reset,
warm-up and drain. An input counts only when `launch_enable` is high at
edge `n` outside reset. Its result reaches the output register at `n+2`.
Sample that Q and `read_valid` together at the consumer's local rising edge
`n+3`. The consumer must accept all valid words.

This removes the falling-edge gate deadline. At FF the
[calibrated preset](../../../wave-lab/reports/calibration/example/hd25cbm/table.json)
allows a 244 ps shortest high phase. The [original bridge](../results.json)
can take 484 ps to produce its two gate-control signals under ±5% derates.
No data mux or clock gate in this design depends on those signals.

Keep the [reset, lock and drain sequence](../../../wave-array/calibration/README.md#start-and-stop-the-tile).
The source can park between requests once the bridge acknowledges the last
read. Invalid slots still cost clock and switching energy. Keep every
driven payload stable around the datapath's launch aperture even in those
slots. A producer can prefill the first payload and repeat the last while
waiting for drain.

## Timing and area

The [six-flop route](results.json) uses **190 µm²** before fillers, 26 µm²
above the original bridge. Mapping excludes `nor3_*` so that an `o31ai_1`
computes drain directly from the three state bits and inverted reset.
Sharing the reset gates on the other register inputs added a logic level
and missed FF setup by 7 ps even at nominal cell delays.

The table gives margins in ps with ±5% early and late delay derates, 20 ps
uncertainty per check and the [source duration guards](../../../wave-eda/calibration/README.md#clock-assumptions).
Flags include both `launch_enable` and `read_valid`. Width is the smaller
margin over the two clock polarities at the modeled consumer.

| Corner | Period | Bridge setup / hold | Read data setup / hold | Flags setup / hold | Width |
| --- | ---: | ---: | ---: | ---: | ---: |
| TT | 900 | 158 / 399 | 370 / 274 | 492 / 174 | 114 |
| FF | 500 | 27 / 240 | 146 / 161 | 231 / 96 | 40 |
| SS | 3300 | 373 / 1503 | 1203 / 1027 | 1715 / 579 | 275 |

[OpenSTA](output.tcl) reads the two extracted layouts separately with
aligned clock roots, 100 ps input transitions and 3 fF per output,
including the receiving pin. It applies each output's arrival and slew to
a [`dfxtp_1` receiver](sink.v). Its clock leaf models the insertion,
slew and pulse widths of the Hamming result bit 0 flop, `_32_/CLK`.
No extra wire delay is included between the output port and receiver.

At FF the shortest cycle is 494 ps. The worst data path needs 603 ps
from the source root through Q and receiver setup. A receiver at that root
would miss by 109 ps. Matching the local leaf gives at least 255 ps of
clock insertion, leaving 146 ps. The later clock also costs hold margin.
The flag paths can tolerate another 96 ps of late skew in this model.

The bridge and output checks do not establish ±5% tolerance of the
two-cycle Hamming logic. The source, clock distribution between blocks,
receiver placement and external wiring remain models. Their area is
excluded. The asynchronous `run` input enters a two-flop synchronizer.
The timing screen covers the second stage and reports synchronous reset
timing separately. It gives no metastability rate.

## Verify and rebuild

Run from `wave-physical`. Python tests replay the timing budgets and reject
the early root clock. The Yosys induction proof checks the original launch
and drain protocol and every read token after reset, allowing arbitrary
subsequent commands and resets.

```sh
python3 -B -m unittest discover -s clock/fast
yosys -s clock/fast/proof.ys
```

Configure [routing](../../route/README.md), rebuild the
[Hamming example](../../../wave-lab/reports/calibration/example/)
and use a fresh name for the bridge. Use the matching table if the route
inputs change.

```sh
clock/fast/run.sh example_bridge
python3 -B clock/fast/receive.py build/clock/example_bridge \
  build/trials/hd25cbm/route/small_hd_wave \
  ../wave-lab/reports/calibration/example/hd25cbm/table.json
```

The first command writes bridge timing to `results.json` in its build.
The second writes `readout.json` and prints the margins. The
[raw-clock bench](raw.py) uses the RTL bridge, the timed Hamming and
sensor netlists and nominal SDF. Its [monitor](monitor.sv.in) associates
the RTL token with that cycle's local read edge. The
[traffic checker](traffic.py) verifies the
[archived stream](../../../wave-lab/reports/calibration/example/hd25cbm/traffic.json)
against the raw trace, including drain and restart.
