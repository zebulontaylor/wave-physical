# Compare registered and wave timing on the compact tile

The registered layouts use the same mapped dot product, four copies,
64 input registers and 40 output registers as the wave layouts. Their
intermediate register banks change the number of clocks from launch
to the registered result. Both designs launch one operation per clock.
For a period `T` in ps and a depth `K`, nominal throughput is
`1000 / T` billion tiles per second and registered result latency is
`K × T` ps between clock roots. For a physical capture offset,
add the capture clock insertion and subtract the launch clock insertion
to measure latency between the local clock pins. A tile evaluates four
dot products.

## Route a new pipeline

Start in `wave-physical` with the [routing environment](../../route/README.md)
and the mapped `compact1` dot product. Choose an unused trial directory.
For example, build, route and measure a three-cycle version with

```sh
python3 -B pareto/pipeline/build.py 3
python3 -B pareto/route/run.py pipe3
python3 -B pareto/route/paths.py pipe3
```

The [mapper](../pipeline/build.py) schedules the logic and verifies
the latency and arithmetic against RTL. The [driver](run.py) checks
the mapped netlist, RTL, Liberty, proof and register-bank dimensions
before running the shared router and timing screen. Use `--verify-only`
on a prepared map to check those inputs without routing. The runner
refuses to replace a layout. It uses the normal route lock and the
same 260 µm core, placement padding, clock tree and routing checks as
the wave trials. A large register bank can exceed the requested 36%
padded placement density. OpenROAD then raises its global placement
target to the minimum feasible density on the same rows. Both targets
and the occupied area before fillers are in the path report.

The default route summary is
`build/trials/pipe3/route/tiledcompact_pipe/trial.json`. Each register
path must close in one cycle, including paths that only pass a value
to a later bank. The summary's `pipeline_cycles` gives the complete
latency. The archived two-cycle `compact_cut15` predates that field.

For a matched drive-strength comparison, rerun the mapper with
`--launch-drive 2` and a new output path. This changes the launch
register cells. Keep the selected partition and intermediate
registers fixed when comparing drive strengths.

```sh
python3 -B pareto/pipeline/build.py 4 --launch-drive 2 \
  --out build/trials/pipe4d/tiledcompact_pipe
python3 -B pareto/route/run.py pipe4d
python3 -B pareto/route/paths.py pipe4d
```

## Route a wave candidate

Use the [archived repair plans](../../../wave-eda/balance/pareto/plans)
with the same mapped kernel. The example uses three cycles and the
`tile_k3` plan. Substitute the matching name, plan and capture index
for another candidate.

```sh
python3 -B scripts/trial.py --name tile_k3 --wave-cycles 3 \
  --top tiledcompact_wave --bits 64 40 0 --core-um 260 \
  --rtl ../wave-array/rtl/tiledcompact.sv --extra-rtl ../wave-array/rtl/dot4compact.sv \
  --tile-map build/trials/compact1/dot4compact_wave \
  --plan ../wave-eda/balance/pareto/plans/tile_k3.json
python3 -B pareto/route/paths.py tile_k3
```

The wave summary's `wave_cycles` gives the number of clock periods to
the output capture edge. The default is two when the field is absent.
The [period solver](../../../wave-eda/timing/window.py) checks late data
against the capture edge, early data against the following launch and
arrival spread at each combinational output. Both families use a 20 ps
timing uncertainty, propagated clocks, 100 ps clock input transitions,
the same SPEF at TT, FF and SS, and required high and low clock widths.
The wave screen also uses a 20 ps internal guard. The route comparison
ends at the tile registers. The [FIFO load analysis](../../boundary/README.md)
is a separate integration check.

Use the following plans with the same command to reproduce the later
layouts. The [sized plans](../sizing/README.md) also change drive strengths.
The other plans live in
[`wave-eda/balance/pareto/plans`](../../../wave-eda/balance/pareto/plans).

| Trial | Capture index | Plan |
| --- | ---: | --- |
| `tile_k3b` | 3 | `tile_k3b.json` |
| `tile_k3c` | 3 | `tile_k3b.json` with `--capture-clock-stages 1` |
| `tile_k3d` | 3 | `pareto/sizing/kh3s.json` |
| `tile_k3e` | 3 | `pareto/sizing/kj3s1475.json` |
| `tile_k3f` | 3 | `km3-1450--35.json` |
| `tile_k3g` | 3 | `kl3-1400-a.json` |
| `tile_k3h` | 3 | `kl3-1460-d.json` |
| `tile_k4` | 4 | `tile_k4.json` |
| `tile_k4b` | 4 | `pareto/sizing/kh4s.json` |

## Measure a physical capture offset

`--capture-clock-stages 1` inserts one `clkbuf_1` ahead of a separate
capture subtree. The insertion delay includes the subtree and its wires.
The [refit driver](phase.py) uses one `clkbuf_8` instead. It copies the
original mapped circuit and restores the mapped cell locations from
the seed's final DEF before adding the new capture branch. CTS and
legalization can displace cells. The router then routes signal and
clock nets together. `refit.json` checks the I/O locations and counts
unchanged instance locations and byte-identical signal net records.

```sh
python3 -B pareto/route/phase.py tile_k3d tile_k3phase
python3 -B pareto/route/paths.py tile_k3phase
```

The wiring audit requires each capture register's clock path to include
every inserted buffer in order. It rejects these buffers on launch paths.
The measured clock skew is already present in the routed timing windows.
Adding an extra capture phase in a simulator would count it again.

In [`tile_k3phase`](tile_k3phase.json), the TT capture clocks arrive
590–660 ps after the launch clocks. The [placement audit](shift/seed/refit.json)
shows 23 of 2,516 cells moved by at most 4.56 µm. The I/O pins kept their
locations and 1,977 of 2,580 nonclock nets kept identical DEF records.
The three-cycle setup and hold limits require at least 1,345 ps and
at most 1,278 ps respectively. A finite input sequence can pass outside
those limits without closing the static window.

For the [shifted tile](shift/tile_k3c.json), compare the source references
using an existing [gate export](../../gate/README.md) and the
[five-word FIFO](../../boundary/README.md) built under `build/boundary/k2`.

```sh
python3 -B pareto/route/link.py tile_k3c
python3 -B pareto/route/ports.py tile_k3c 1478
```

The output `build/pareto/route/tile_k3c/ports.json` checks the 64 launch
flops against a transition half a period after each of three possible
clock references. It uses both data edges, 20 ps uncertainty, 5 ps jitter
and 1,000 ppm drift. At 1,478 ps the launch-zero reference leaves 606 ps
of input setup margin. Capture-zero misses setup by 293 ps. The result
pins have 30 ps of setup margin against the existing five-load receiver
before inter-block skew and wire. That receiver is only a physical load
model here. Its internal logic needs at least 1,844 ps at nominal TT,
and a three-cycle tile would require a different valid schedule. Neither
port check establishes arithmetic correctness at this test period.

For the [refitted tile](shift/tile_k3phase.json), use
`python3 -B pareto/route/link.py tile_k3phase` followed by
`python3 -B pareto/route/ports.py tile_k3phase 1346`. This checks
an even period so each half cycle is an integer number of ps. At TT
the launch-zero source leaves 534 ps of setup margin and 627 ps
of hold margin. The capture-zero source misses setup by 80 ps.
The same five-load receiver leaves 115 ps of setup margin and
910 ps of hold margin at the interface. Its internal 1,844 ps
limit still applies.

## Read the path reports

[paths.py](paths.py) runs OpenSTA on existing routed designs and writes
`build/pareto/route/<trial>/paths.json`. The JSON files beside this guide
archive those results, including the trial, netlist, library and SPEF hashes.
The launch and capture banks are included in `stage_widths`. A wave design
has only those two banks regardless of its capture index. `area_um2` is
the full design area before fillers. The mapped cell area excludes the
additional clock distribution and antenna repair.

Each setup and hold path includes the launch register's clock-to-Q delay,
combinational cell delays, wire increments to input pins, the launch clock
arrival minus the capture clock arrival and the library check. The wire
increments include the final D pin. Wire load also affects the cell delays.
The extractor requires these components to reproduce the reported slack
within 0.05 ps. For setup, `bound_ps` is the elapsed time required before
applying uncertainty. For hold, it is the time available against the next
launch before uncertainty. For a wave with zero phase offset the endpoint
checks are

```text
K × T       ≥ setup.bound_ps + 20
(K − 1) × T ≤ hold.bound_ps − 20
```

Use `window` for the actual integer bounds. The screen rounds each arrival
and library check outwards before combining them, then applies internal
spread and pulse limits. For example, at TT the [first three-cycle
wave layout](tile_k3.json) has raw setup and hold bounds of 6,060.97 and
4,076.02 ps. At 2,028 ps its raw hold budget after uncertainty is only
0.022 ps. Per-field rounding yields a 2,028 ps lower bound and a 2,027 ps
upper bound, so that trial fails the common static screen.

Run `python3 -B pareto/route/pulses.py pipe6` to inspect the limiting
clock pin at each corner. The [pulse table](pulses.tsv) collects the
per-trial files in `build/pareto/route/<trial>/pulses.tsv`.
Omit the trial name to measure every archived layout. Run with
`--collect` to write the combined table under `build/pareto/route/`.
At a 50% source duty cycle, the required period is twice the sum of
the minimum pin width, the measured width loss and uncertainty, rounded
up to ps. For example, the six-stage SS clock has a 2,252.55 ps minimum
high width at `m1_167/CLK`. The propagated clock loses 982.67 ps of the
high phase, so the period must be at least 6,511 ps after uncertainty.

`max_same_pin_aperture_ps` takes the larger rise/fall setup and the larger
rise/fall hold for each endpoint, then maximizes their sum over endpoints.
`ideal_floor_ps` is the larger of that aperture plus two uncertainties and
the measured clock pulse floor. It is a hypothetical limit for perfectly
equalized arrivals with the same endpoint checks. It ignores how much
padding would be needed, internal pulse survival and any changes to
clock loads or slew. Use measured periods, variation and timed simulation
to compare operating points.

Run `python3 -B -m unittest discover -s pareto/route` for the offline
arithmetic, coverage and report checks.
