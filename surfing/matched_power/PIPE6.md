# Check the six-stage tile at its gate-tested clock

**Reject 1,379 ps as an electrical reference for energy or throughput.**
The [gate run](../../pareto/gate/results/pareto_pipe6_floor.json)
matched 10,000 products. The [coupled TT transient](pipe6_1379.json)
returned all 240 expected output bits, but two midpoint banks missed
setup and three input flops missed the internal Q check. The two runs
use different device models, stimuli and timing criteria.

| Tightest setup check | Launch index | Available (ps) | Bank budget (ps) | Margin (ps) |
| --- | ---: | ---: | ---: | ---: |
| `m4_57` | 1 | 234.158 | 291 | −56.842 |
| `m5_38` | 2 | 230.895 | 378 | −147.105 |

The input flops passed guarded setup and hold by at least 612.249
and 464.793 ps. Of 7,748 D/Q checks across all banks, three launch Q
values were high but below the 1.62 V threshold at the next clock.
Bits 61 and 53 missed on launch 3 and bit 57 on launch 4.

The 17.969 ns burst drew 510.180 pJ, or 85.030 pJ per completed
product, at a mean 28.39 mW and a sampled peak of 139.63 mW.
Launch intervals 3–5 averaged 56.613 pJ. The two changing-input
intervals among them averaged 58.196 pJ. None of the six useful
launches coincided with a valid output capture. These measurements
diagnose the rejected setting and cannot establish a power ratio
for two working tiles.

## Physical model

The [deck](deep.py) uses the routed `pipe6` Verilog and SPEF. All
1,809 non-fill, non-tap instances match the DEF, including 796
`dfxtp_1` flops, the clock tree with 15 dummy loads and 11 antenna
diodes. They occupy 23,233.5328 µm² on a 280 × 280 µm die.
The network contains 6,664 wire resistors, 7,621 grounded capacitors
and 7,817 distinct coupling capacitors. The
[HD schematic approximations](../reference/README.md#model-the-cells-and-wires)
apply to the cells, including estimated junctions and standard NFET
models for four DFF pass devices.

The [same six products](README.md#what-the-energy-includes) use TT,
25 °C, 1.8 V, a 5 ps maximum step, 80 ps ramps, 6 fF per output and
data transitions centered 135 ps before the root clock. The clock
has 50% duty. Six drain clocks repeat the last input. Supply energy
includes fill, drain and the observed tail. It excludes energy
delivered by the ideal data and root clock sources.

## Timing screen

The [checker](measure.py) measures each D pin's contiguous 10/90%
interval at its local 50% rising clock. The input bank uses the
actual data and clock wires. The other banks use the same test,
including during drain whenever the captured word is defined.
All seven banks use the [same guards](README.md#physical-and-functional-checks)
as `pipe2d`. The [constraint calculation](deep_limits.py) includes
both data-slew rectangles when a transition exceeds 500 ps.
It takes the worst constraint across the entire bank's slew range.
The largest slew and smallest D interval can belong to different pins.

Each internal Q must reach 10/90% by the next local rising clock
(one period after the last clock for the final check). The record
also counts 142 misses at the earlier `pipe2d` diagnostic instant
of 0.9 periods after the root edge. Only the next-local-clock test
determines the internal Q verdict. The result Q and the 40 output
ports retain the 0.9-period read after root edge 6, or 9,515.1 ps
from launch. The 9,396–10,550 ps common output interval includes
20 ps on both sides. All Q pins and ports must also have the
expected half-supply transitions between valid reads.

## Reproduce

From `wave-physical`, replay the [saved current](pipe6_1379.iv.gz)
and recompute the constraints from the measured extrema. The command
prints the electrical violations and exits with status 1 for this
failed operating point. The unit tests check that the veto persists.

```sh
python3 -B -m surfing.matched_power.deep_verify
python3 -B -m unittest discover -s surfing/matched_power
```

To recheck every pin, restore `build/trials/pipe6/route/tiledcompact_pipe`
and set [`SKY130HD`](../../README.md#map-and-time-the-designs) to the
pinned HD library directory. Use [ngspice with KLU](../README.md#reproduce)
and a fresh work directory. The deck builder fetches the pinned
`clkinv_1`, `clkinv_8` and `clkinv_16` models and checks their hashes.

```sh
work=$(mktemp -d)
nice -n 15 python3 -B -m surfing.matched_power.deep "$work/floor" --simulate
nice -n 15 python3 -B -m surfing.matched_power.deep_verify \
  --record "$work/floor" --out "$work/archive"
```

For a slower clock, add `--period 1600` to both commands in a fresh
directory. Add `--stress` to both for the separate
[nine-word stream](../../../wave-eda/surfing/transfer/routed/guide640_extremes_plan.json).
The six-word stream finishes launching before the first result
capture. Intervals 3–5 measure indexed launches and only 3–4 change
the input. The nine-word stream also has simultaneous useful launches
and captures at indices 6–8. The clocks and operands must pass their
checks before the corresponding windows can support a comparison.
