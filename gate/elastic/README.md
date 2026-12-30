# Stream routed tiles through a reserved FIFO

A source clocked with the first output register can feed the registered
`compact_cut15` tile directly. The same source overwrites the current input
of `tile_r3` before its delayed launch clocks arrive. At TT the first
accepted word should produce `4d0aa3f077`. The wave tile instead delivers
`4f8f070d19`, the next word's product, with the original tag.

Both tiles work when a falling-edge bank holds the operands through the
delayed launch. Each transfer completes four unsigned dot products.
The [cut traces](results/elastic_cut/transactions.json) and
[wave traces](results/elastic_r3/transactions.json) use identical traffic
and include the failed controls.

| Corner | Periods, cut / wave (ps) | Continuous rate (Mtiles/s) | With stalls and drains (Mtiles/s) |
| --- | ---: | ---: | ---: |
| TT | 3200 / 3000 | 312.500 / 333.333 | 243.360 / 259.584 |
| FF | 2000 / 1900 | 500.000 / 526.316 | 389.376 / 409.870 |
| SS | 13500 / 12400 | 74.074 / 80.645 | 57.685 / 62.803 |

Continuous rate is the interval between consecutive transfers after fill.
The last column counts 20,591 transfers over 26,441 edges, excluding two
initial reset edges. The workload starts with 10,000 consecutive requests
and four drain edges. Two launches precede a 32-cycle stall. Two resets
discard seven operations. Periodic stalls and bubbles follow, with eight
final drain edges. Latency from acceptance to transfer ranges from 4 to
34 cycles and averages 4.890. The FIFO converts the capture at `n+2` into
a write at `n+3`, so the first transfer is at `n+4`.

## Source and receiver timing

The [bench](elastic_gate_tb.sv.in) replays the same offer sequence in three
modes. Every mode models the rise and fall clock-to-Q of the loaded cut
input flop `d00_173_` at each corner (695.219 and 516.138 ps at TT).

* `root` releases the next word 1 fs after the root edge plus clock-to-Q.
  Both tiles sample newer operands in all three corners.
* `matched` releases it from the rising clock at output bit zero. At TT the
  cut has 424.945 ps hold slack and the wave tile misses by 662.588 ps.
  The [static cm3100 control](results/cm3100.json) has 431.677 ps of
  hold slack with the same source at 3100 ps. This control only checks the
  input interface.
* `falling` adds 64 data registers on the actual falling edge of that
  clock. They use the same clock-to-Q model. A native falling-edge
  source could instead supply the operands directly. The producer keeps
  valid and the 16-bit tag with the request until acceptance. It uses
  ready from the preceding root edge to advance or repeat the offer.
  The extra bank takes half a local cycle within the existing preparation
  cycle. It adds no acceptance-to-transfer cycles.

The [cut budgets](results/elastic_cut/interface_margins.json) and
[wave budgets](results/elastic_r3/interface_margins.json) are in fs.
They apply ±5% to source clock-to-Q and input wire delay, 20 ps uncertainty,
20 ps differential skew, 5 ps jitter and 1000 ppm drift. The falling
bank's ingress has 732.846 / 681.942 ps left at TT for setup and wire
delay after guards. The FF wave case leaves 379.273 ps. The ready return
also needs to fit the reported producer setup and hold budgets.

Only the tile uses nominal propagation SDF in simulation. The
[separate FIFO route](../../boundary/README.md) measures the 40-bit
boundary and checks the loaded tile outputs against each FIFO aperture.
The narrowest loaded hold slack after skew is 51 ps at FF on the wave
tile. These estimates exclude wiring between blocks. The bench uses
the [RTL boundary](../../../wave-array/elastic/wave_boundary.sv) with 16
additional bits per word for a two-bit epoch and 14-bit sequence number.
Those tags add 48 pipeline and 80 storage bits beyond the standalone
FIFO's 218 registers. The source, extra bank, tag logic, downstream
consumer and complete connected clock tree still need physical timing.

## Reproduce the comparison

From `wave-physical`, start with [gate exports](../README.md) named
`compact_cut15`, `tile_r3` and, for the static control, `tile_cm3100`.
The generator verifies each raw and annotated SDF against its manifest.
It replaces only the generated `elastic_cut` and `elastic_r3` trials.

```sh
python3 -B gate/elastic/prepare.py
../wave-lab/scripts/cae.sh wave-elastic elastic_cut
../wave-lab/scripts/cae.sh wave-elastic elastic_r3
python3 -B gate/elastic/control.py
```

Use the printed `build/vcs/run.*` directory for each trial as `$logs`.
Run `python3 -B gate/elastic/margins.py "$logs" --boundary boundary` to
write `interface_margins.json` beside `transactions.json`. The
[postcheck](check.py) rebuilds every operand, tag and expected sum,
checks each launch pin on its own clock and verifies valid outputs even
while stalled. Negative controls must fail at launch, write and transfer.
A simulator pass alone only checks the protocol counts. Require zero
regression, transfer and validation exit codes in `summary.log`.
