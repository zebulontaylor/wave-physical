# What a streaming arithmetic block must beat

The [automatic tile placement](placed.json) occupies **46,684.77 µm²**.
It needs a period below **560.990 ps** to beat the best TT registered
throughput per occupied area. At 624 ps, four copies of `pipe2d` already
meet the stream rate in 43,924 µm² of cells. A 624 ps candidate at this
placement's area would need to save more than 2,760.77 µm², or show
that distribution and collection cost the replicated design at least
that much more. The placement has no measured operating period.

Each useful launch produces one result. For the dot, that means one
10-bit sum of four unsigned 4-bit products. The tile consumes shared
rows and columns and produces four such sums. Four arbitrary independent
dots do not share these operands, so we compare each workload separately.

## Steady streams

The [machine-readable report](results.json) checks the
[registered depth sweep](../../../wave-eda/variation/pareto/README.md)
on a 1 ps grid at zero added phase. It includes all registered layouts
and the unpadded tile at one cycle. The sweep checks input alignment,
clock pulses, 20 ps uncertainty and period error of 5 ps plus 1000 ppm.
Each corner chooses its own clock. The 50,000 ppm rows add the
sweep's ±5% data stress and 20 ps differential skew.

| Model | Best density | Period (ps) | Fastest lane | Period (ps) |
| --- | --- | ---: | --- | ---: |
| TT | pipe2d | 2385 | pipe8 | 1360 |
| FF | pipe2d | 1507 | pipe5 | 979 |
| SS | pipe2d | 10313 | pipe8 | 6470 |
| TT ±5% | pipe2d | 2523 | pipe8 | 1360 |
| FF ±5% | pipe2d | 1602 | pipe8 | 1000 |
| SS ±5% | pipe2d | 10826 | pipe8 | 6470 |

FF `pipe5` has a connected negative delay, so its FF result is static
only. The TT gate table accepts periods above or equal to the static
floor with a matching route, zero phase, 10,000 passing launches and
complete intermediate and output coverage. It excludes the passing
1,345 ps gate sample on `pipe8` below its timing floor. The [standalone
dot controls](../../../wave-lab/reports/arithmetic/README.md) use the
older 20 ps routed timing screen without the sweep's added source errors.

For a target spacing T, `rates` reports three costs before steering,
clock generation, backpressure or independent-domain crossings.

- Fractional area equals the minimum registered area × period divided
  by T. It is a density limit attainable with large pools.
- Identical lanes take turns. Each runs at N × T with N rounded up
  from its minimum period divided by T. Capture comes D lane periods
  after acceptance. The reported lane count charges every replica.
- A mixed pool minimizes area over integer copy counts whose rates sum
  to at least 1/T. This assumes independent traffic, buffering and
  collection. An aggregate rate does not guarantee regular delivery.

At the automatic tile's area, three `pipe2d` and one `pipe3a` reach
575.32 ps equivalent spacing. Four identical `pipe2d` reach 596.25 ps.
The [routed registered surfing dot](../../surfing/readout/REGISTERED.md)
uses 15,217.09 µm². Its six-word 640 ps sample clears the 846.23 ps
density threshold against the 3,739 µm² low-sum cut at 3,444 ps.
The dot sample has no matching stress qualification. It is a separate
implementation from the automatic tile.

## Finite batches

For B independent words ready at time zero, the conventional pool gets
enough input and output ports to use all its lanes in parallel.
[compare.py](compare.py) merges their capture times D×T, (D+1)×T, …
and minimizes time to the Bth result over every pool that fits the
candidate area. The best mix can change with B. The candidate must beat
that time with (B−1+K)×T from first launch to last capture. It uses
B+K clock edges including K dummy launches. K=3 is a hypothesis for
the placement, taken from the routed registered surfing interface.
The calculation ends at the capture edge and excludes clock-to-Q.

For the placement, beating the best equal-area pool for 6, 32 or 256
results requires at most 894, 631 or 582 ps respectively on the 1 ps
grid. Short bursts can favor lower capture latency. A clock stop,
rearm delay or explicit spacer increases total time. Include it before
applying this test to a gapped stream.

## Energy and electrical evidence

The [matched TT current traces](../../surfing/matched_power/README.md)
include on-tile clock trees, dummy loads, fill and drain. Six useful
`pipe2d` inputs plus two drain clocks draw 163.96 pJ, or **27.33 pJ
per completed tile**. The common simultaneous input and capture
intervals 3–5 average 23.95 pJ per cycle. At one tile per 624 ps,
holding this short-sample energy constant gives a 38.38 mW target.
The two intervals with changing inputs average 29.79 pJ. Four lanes
serving a single six-word burst would incur eight drain clocks in
total. Their per-lane transitions, tails and steering need a separate
measurement. The single-lane burst integral cannot price that split.

The [rejected 1,379 ps pipeline](../../surfing/matched_power/PIPE6.md)
missed internal Q and setup checks despite correct output bits.
The [624 ps registered surfing tile](../../surfing/readout/REGISTERED.md)
failed reset checks in the nine-word stress burst. The report retains
the energy and input counts of failed settings, credits zero qualified
results and leaves energy per qualified result undefined. A nominal-only
sample records the actual tested burst without asserting stress coverage.
The observation interval includes startup and the final tail.
Power delivered by ideal input and source-clock drivers is excluded.

The separate Liberty estimates in `power` include the local clock portion
within the total. The [dot](../../power/README.md) uses 9.154 pJ per
result at 3,700 ps, including 1.750 pJ of clock energy. At 720 ps the
same energy would allow 12.71 mW. This projection assumes matched
activity. It does not establish a comparison to a short transistor burst.

## Regenerate

Run from `wave-physical` with sibling checkouts. The placed preflight
uses the weak profile, replicated launches, two levels of early capture,
balanced spread placement, utilization 0.47826, placement seed 38 and
mapping seed 674231. Its boundary and timing cells cost 4,754.56 and
5,315.10 µm² within the total. The report uses occupied cell footprints
throughout, excluding whitespace and off-block infrastructure.

```sh
python3 -B pareto/stream/compare.py --check
python3 -B -m unittest discover -s pareto/stream
```

Omit `--check` to update the JSON when a routed archive changes.
The replay verifies archived current samples and includes new
`surfing/matched_power/pipe6_*.json` cases with matching current files.
