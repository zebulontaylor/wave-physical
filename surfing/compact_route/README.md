# Route the compact surfing tile

Measure the occupied area, row area and signal wiring of the 2×2
[`cut2` arithmetic graph](../compact/design.py). The tile accepts 64 held
data inputs and exposes 40 receiver outputs. Each transmitter drives four
true/false pairs. Three-input parity cells reduce the number of levels,
and the receiver can take some sum bits up to two levels early. The pulse
tree replaces empty subtrees with loads.

## Generate the cells and route a dot

From `wave-physical`, use the [cell generator](../autocell/README.md)
with Magic and KLayout, the [OpenROAD environment](../../route/README.md)
and a C++17 compiler named `g++`. Choose a new trial name for each run.

```sh
python3 -B surfing/compact_route/refine.py dot4_tight --dot4 --profile tight --controls --regenerate --iteration-reports
```

This command starts from the measured SPICE circuits. It places and
routes the transistors, checks device connectivity and runs cell and
abutment DRC. It then checks the new LEF and extracted SPICE bytes
against the archived libraries, places the block, routes its signals
and audits the extracted parasitics. Look in
`build/surfing/compact_route/dot4_tight_cells` for the generated views and
`build/surfing/compact_route/dot4_tight/audit.json` for the block result.
Use `--inputs-only` to stop before OpenROAD and inspect the initial
netlist and master assignments in `dot4_tight_seed`.

The dot uses 242 arithmetic and relay cells, 42 interface cells and
103 timing cells. The 28 padding capacitors use area estimates and
synthetic pin access. The 387 active cells use generated metal,
including every timing inverter. `graph.json` records the layout
master for each instance under `physical_kinds`. The first four
inverter pairs use NMOS widths of 0.55, 0.55, 0.80 and 0.95 µm.
The remaining pairs use 1.15 µm. This selection takes precedence over
the nominal ladder widths in `source.spice` for extracted replay.
The generator checks each cell and a mirrored array with aligned
contacts. OpenROAD routes between the cell pin shapes. The separate
[dot assembly](../assembly/README.md) joins implants and aligns the
supply contacts for the neighbours in the routed 480 nm dot.

| Options | Arithmetic (µm²) | Timing (µm²) | I/O (µm²) | Pads (µm²) | Total cells (µm²) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `--profile auto --controls` | 11,576.10 | 1,754.18 | 2,212.12 | 362.85 | 15,905.25 |
| `--profile tight --controls` | 9,674.28 | 1,328.77 | 1,841.77 | 362.85 | 13,207.67 |

These are cell footprints before routing. Both versions use the same
gate graph and held inputs. `auto` uses 690 nm gate pitch and `tight`
uses 480 nm. Omit `--regenerate` to use the checked library files.
Omit `--controls` to keep the original timing and I/O library, which
also restores the original pulse ladder.

The three routed dots below have 754 loaded nets, 1,557 connected
sink pins and zero router violations. The 480 nm dot has the smallest
peak load on data wires. Its timing leaves carry more capacitance.

| Layout | Core rows (µm²) | Wire length (µm) | Peak TX wire (fF) | Peak internal data wire (fF) | Peak timing leaf (fF) |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Inset](dot4_inset.json) | 25,689.64 | 26,357.63 | 12.88 | 27.46 | 26.26 |
| [Generated 690 nm](dot4_auto.json) | 29,323.12 | 27,799.39 | 33.58 | 37.19 | 27.31 |
| [Generated 480 nm](dot4_tight.json) | 23,962.98 | 26,606.01 | 13.22 | 16.28 | 33.00 |

OpenRCX reported a self-loop on the 480 nm dot's `xrx4/clear` pin
and skipped that segment. The extracted reset net reaches all ten
receivers. Its detailed reset load has this limitation. Neither the
data rails nor the timing network produced that warning. The
[router limitations](../wires/README.md) include skipped
`LEF58_ENCLOSURE` rules without cut classes.

## Reproduce the inset layouts

From `wave-physical`, the first command builds a tile with four dot
products. The second builds a standalone dot with dedicated transmitters.

```sh
python3 -B surfing/compact_route/refine.py cut2_paired --tile --iteration-reports
python3 -B surfing/compact_route/refine.py dot4_inset --dot4
```

Each command routes a placement and runs extraction and the wiring
audit if routing succeeds. The [paired tile](diagnostics/cut2_paired.json)
was interrupted in pass 30. The last completed pass reported a met2
short. Its 22 reflected gates and 46.37% occupancy cleared the initial
parity pin screen, but it has no validated parasitics. The earlier
[short control](cut2_short.json) supplies the complete shared-TX4 result.
Look for `audit.json` in `build/surfing/compact_route/TRIAL`. The initial
placement lives beside it in `TRIAL_seed`. Both OpenROAD passes use the
shared route lock. The first pass fixes the timing chains, places the
remaining cells, and checks power rail clearance. The second pass uses
the [optimized placement](#reduce-the-longest-rail-spans) with the same
cell masters and I/O locations. The commands generate coordinates and
routes from the circuit and the LEF views. They take the metal inside
each cell from its library.

The [routing script](../wires/route.tcl) uses met2 through met5 for
signal wiring and reserves 10% of the tracks during global routing.
`results.json` requires a complete detailed route with zero router
violations. The [SPEF reader](../wires/report.py) checks the driver,
sink pins, resistance connectivity and summed capacitance of every
loaded net. `rc.json` reports wire capacitance in fF and maximum
driver-to-sink resistance in ohms per net. Coupling counts in full on
each incident net. The load excludes the cell pins, devices and explicit
padding capacitors in the circuit model.

The audit checks the source placement, recomputes the area from the
DEF instance list and LEF widths and checks both rails of every output.
It writes `audit.json`. Use `--placement-only` with the audit command
to write `footprint.json` before extraction. The half-perimeter wire
lengths in the placement report describe pin spans, so detours and
inter-layer connections can make routed wires longer.

To reproduce the earlier short control with its original timing
assignments, run

```sh
python3 -B surfing/compact_route/route.py cut2 short
python3 -B surfing/compact_route/audit.py cut2_short
python3 -B -m unittest discover -s surfing/compact_route
```

## Count the same cells

The data network uses the five [drawn dense gates](../dense/short.lef),
including the dense three-input parity gate. Boundary and timing cells
use the [TX4](../layout/alternate.lef) and [support](../layout/support.lef)
layouts. Each padding load occupies a whole number of double-height
sites at 0.598624484 µm²/fF, rounded up. These pad footprints use
synthetic pin access. The design excludes external launch and capture
registers, control logic, fillers and endcaps.

| Area (µm²) | [Earlier TX4](../wires/fanout.json) | [Short](cut2_short.json) | [Inset placement](diagnostics/cut2_inset.json) |
| --- | ---: | ---: | ---: |
| Arithmetic and relays | 133,728.26 | 45,403.55 | 38,136.58 |
| Pulse distribution | 10,379.96 | 5,064.86 | 5,064.86 |
| Transmitters and receivers | 7,126.84 | 7,126.84 | 7,126.84 |
| Padding loads | 6,215.96 | 1,481.42 | 1,481.42 |
| Total cells | 157,451.01 | 59,076.66 | 51,809.69 |
| Core rows | 286,925.18 | 108,253.82 | 94,310.45 |

All three layouts in this table target 55% occupancy. The short layout places 1,580
instances on 60 rows of 721 sites each. Each site measures 0.46 × 5.44 µm.
The cells fill 54.57% of these rows. The 351.84 µm square die includes
the 10 µm margins. Cell area falls 62.48% and row area falls 62.27%.
The [inset library](../dense/inset.lef) saves three sites on each of
968 data gates. Its 56 rows of 673 sites each are 54.94% occupied,
and its die side is 330.08 µm. That first inset placement retained six
met2 conflicts and has no extracted result. Compare a design that also requires
registered interfaces using the
[separate register budget](../area/README.md).

The [strong](../dense/strong.lef) view has identical pins, sizes and
metal obstructions to `short`, so it shares this routing geometry. Its
transistor sizes differ. The smaller [joined](../dense/joined.lef)
layout changes the geometry and needs a separate route. To price it
without placing or extracting it, run

```sh
python3 -B surfing/compact_route/route.py cut2 joined --inputs-only
```

The resulting `graph.json` gives 54,232.01 µm² of cells at the same
interface boundary. Geometry alone establishes neither pulse survival
nor an operating period. The source deck uses 480 ps to generate the
input pattern, and OpenROAD has no timing arcs for these custom masters.
Use the extracted loads for electrical checks. Router checks cover the
abstract signal route. Full-chip layout verification, power integrity
and process variation need separate analysis.

## Avoid blocked output pins

All six remaining conflicts in the first inset placement involved
`sxor3:yf`. The output patch centres were 0.23 or 0.69 µm horizontally
from a power via stack on the adjacent rail. Five spacing violations
and one short remained when routing was interrupted. The fixed metal
itself passed the met2 clearance check. To inspect a failed route that
wrote a residual `drc.rpt`, run

```sh
python3 -B surfing/compact_route/audit.py cut2_inset --diagnose
```

`--iteration-reports` on the route command also keeps intermediate
`drc.rpt-N.rpt` files. If a process terminates without writing a
final report, give the audit command the observed nonzero status via
`--diagnose --exit-code N`. A log-only diagnosis records counts and
layers. It cannot identify the position or net of a short.

The tile command reads the fixed power patches from the seed DEF.
It mirrors parity cells in place when the `yf` centre is closer to the
rail than the second met3 track and falls within the width of a met3
power patch plus 0.465 µm at either end. That allowance
combines 0.3 µm spacing and half of a 0.33 µm signal landing. This is
a placement heuristic. Detailed routing still checks every wire and via.
The 46% target gives routing more room. The audit verifies that each
selected parity pin moved clear of the patch. Use `--guard-outputs` to
enable the same check for a standalone dot.

## Reduce the longest rail spans

The [optimizer](squeeze.cpp) moves, mirrors and swaps cells on legal
rows while keeping the timing chains fixed. It scores each data net
with the squared span of its pins and an increasing penalty above a target.
The tile targets 62 µm for transmitter rails and 53 µm for other data rails.
Horizontal and vertical distances have weights 1.05 and 0.95, based on
the relative wire capacitances on the short layout. A separate penalty
keeps cells from filling the centre of the design and blocking routes.
These targets guide placement. A detour or coupling can still make the
extracted load too large.

The [pulse clustering pass](../grouping/compact.py) exchanges equivalent
loads among leaves of the same tap, then moves the affected inverters
and pads. The audit repeats the placement, checks the resulting instance
coordinates and rebuilds the exact SPICE connections. A simulation must
use the new assignments. Call `reapply(deck, graph)` from
`surfing.grouping.compact` if the input timing changes.

The [standalone dot](dot4_inset.json) uses 32 two-output
transmitters, ten receivers and one timing chain. It applies the same
moves and exchanges with a 42 µm target for all data rails. Its 415
cells occupy 13,728.17 µm² on 25,689.64 µm² of rows. The router reports
zero violations, and the extracted 754 loaded nets reach 1,557 sink pins.
The 128 transmitter wires have a 95th percentile load of 9.88 fF and a
maximum of 12.88 fF. The other 484 data wires reach 12.14 fF and 27.46 fF
respectively. Four copies would occupy 54,912.67 µm² of cells before
any shared input distribution or clock alignment. The standalone dot
has no wires between copies.

## Route four local dots together

After routing `dot4_tight`, use its checked placement as the template
for one integrated tile.

```sh
python3 -B surfing/compact_route/repeat.py cut2_tx2 --source dot4_tight
```

The [circuit builder](../compact_rc/tile.py) connects each of 64 held
input bits to two local transmitters. The 128 transmitters each drive
two pairs of rails. The [placement generator](repeat.py) mirrors the
four copies about power grid boundaries and puts the clock port near
their common centre. Local gate positions and pulse assignments come
from the dot. OpenROAD routes all nets again, including the shared
inputs, a common clear and one clock with eight loads. The clock source
driving the central met3 port is external to the block.

The [four routed dots](cut2_tx2.json) use 52,830.67 µm² of cells on
108,253.82 µm² of rows. Their 1,548 active cells occupy 51,379.28 µm²
and 112 capacitor proxies occupy 1,451.39 µm². The audit matches 2,840
internal pin spans to the standalone template. The detailed router
reports zero violations. OpenRCX covers 2,946 loaded nets and 6,228
sinks. The shared clock and clear reach 56.85 and 148.03 fF respectively.
The 64 shared input wires reach 79.46 fF at the 95th percentile and
94.03 fF at the maximum, on `d16`.

Use the [per-net wire measurements](ports.json) when estimating the
boundary drivers. Wire capacitance includes coupling and excludes
transistor input capacitance. Each resistance is the shortest path
from the driver to that sink, in ohms. Regenerate the table with

```sh
python3 -B surfing/compact_route/ports.py build/surfing/compact_route/dot4_tight build/surfing/compact_route/cut2_tx2
```

## Compare placement and guide changes

Keep the `dot4_tight` and `cut2_tx2` trials as references. To change
cell placement while preserving the gate graph, timing assignments,
ports and pad locations, run

```sh
python3 -B surfing/compact_route/matched.py dot4_matched
```

The [alternative placement](dot4_matched.json) reduces the 95th
percentile timing-leaf capacitance from 30.53 to 26.77 fF. Its longest
internal data load rises from 16.28 to 33.73 fF on `t190`. Detailed
routing increases total signal length from 26,606.01 to 27,559.58 µm.

The [tile guide comparison](../compact_repairs/README.md) holds
placement fixed and changes only selected routing guides. The largest
transmitter load falls from 32.30 to 18.84 fF and the peak internal
logic load falls from 36.20 to 20.50 fF. To measure latches, drivers
and flops together with the generated cells, use the separate
[registered route](../registered_route/README.md).

## Route the folded dot without padding capacitors

Start with the routed `dot4_tight` from the first example. The
[row placer](../pack_rows/README.md) removes all 28 pad instances,
substitutes the five [folded arithmetic masters](../cell_shrink/README.md)
and legalizes the cells on a 134 µm square floorplan. The pulse-tree
assignments and narrow timing and interface masters stay the same.
To isolate the effect of removing the pads, compare against the
[pad-free dot on the original rows](../padfree/dot4_padfree.json).

```sh
python3 -B surfing/pack_rows/route.py build/surfing/compact_route/dot4_folded --folded --repair-guides
python3 -B surfing/compact_repairs/route.py cut2_folded --source dot4_folded --leaf-guides
```

The first command checks each arithmetic master's layout, extracted
transistor graph and pin access against the cell library. It then
routes and extracts a [387-cell dot](folded/dot4_folded.json). Those
cells occupy 10,978.03 µm² of the 17,476.76 µm² in 24 legal rows.
The die measures 154 µm on each side. OpenRCX covers 754 loaded nets
and 1,529 sink pins. The maximum wire capacitance is 13.35 fF on
transmitter outputs and 37.82 fF on internal logic. Check the
[assembly results](../assembly/README.md) separately. The original
folded dot has two Magic square-spacing markers at the `t82` and
`t157` metal-3 corners despite a clean OpenROAD routing report.

The second command mirrors four dots, trims unused row space and routes
all 64 shared inputs from scratch. Each input drives two transmitters.
The layout check compares 2,840 internal data and pulse spans to the
source dot. The [folded tile trial](diagnostics/cut2_folded.json)
stopped during detailed routing. Its last completed pass had five
remaining markers. The saved placement supports a
[placement-only mask check](../assembly/placed/cut2_folded.json).
There is no routed SPEF or timing result for this tile.
