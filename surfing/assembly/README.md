# Check the routed SKY130A masks

[Assemble](run.py) the generated transistor cells with the signal and
power routes from OpenROAD. Start with the [compiler flow](#assemble-a-compiled-block)
for a new design or [reproduce a fixed route](#reproduce) for comparison.

## Assemble a compiled block

Start in `wave-physical` with the [cell tools](../layout/README.md#rebuild-and-check)
and a completed [compiler route](../compile_route/README.md).
Use the route directory containing `routed.def`, `results.json` and
`graph.json`. For example, assemble the small HD circuit with

```sh
route=build/surfing/compile_route/small_hd_wave
python3 -B surfing/assembly/run.py --compiled "$route" --regenerate
masks=build/surfing/assembly/small_hd_wave
cmp "$masks/small_hd_wave.json" surfing/assembly/compiled/small_hd_wave.json
cmp "$masks/export.json" surfing/assembly/compiled/small_hd_wave_export.json
```

The assembler redraws the cells in temporary storage, checks the route
against the SPICE connections and drive choices, and verifies each
selected LEF macro. The compiler graph selects `tight`, `folded` or
[`weak`](../boost_power/weak.json) arithmetic with `narrow` controls.
The [staggered pin experiment](../exit_access/README.md) also supports
placement checks. All profiles require a route without capacitor placeholders.
Omit `--regenerate` to reuse generated cells. Supply `--library DIR`
for a directory containing `tight/` and `narrow/`. To supply the
arithmetic masks separately, pass `--folded DIR` or `--weak DIR` for
the directory containing `folded.json` or `weak.json`. If the default
libraries are absent, the assembler generates them privately.

Outputs go to `build/surfing/assembly/small_hd_wave/`. Set
`--out DIR --name block` to write `DIR/block/`. Inspect the GDS with
the matching KLayout `.lyrdb` and the summary JSON. A successful run
requires both rule checks, continuous wiring, a transistor graph match
and a second comparison of the exported SPICE subcircuit. The
[export formats](#original-placement) retain capacitance but omit wire
resistance. The two comparisons expect the archived route, tool versions
and library checksums. A new placement or routing changes the hashes.
Treat a nonzero assembly exit as a failed check even if a diagnostic
report exists. The assembler leaves the route unchanged.

The two baseline routes use the same mask flow. For the adder,
replace `small_hd_wave` with `add8_wave` in the commands above.

| Assembled circuit | Cells | MOS devices | Conductors | Probes | Nonzero capacitors |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Small HD](compiled/small_hd_wave.json) | 100 | 1,188 | 184 | 4,049 | [6,336](compiled/small_hd_wave_export.json) |
| [8-bit adder](compiled/add8_wave.json) | 238 | 2,345 | 417 | 9,694 | [13,752](compiled/add8_wave_export.json) |
| [8-bit adder with weak drive](compiled/add8_wave_weak_place.json) | 238 | 2,103 | 417 | 9,477 | [13,702](compiled/add8_wave_weak_place_export.json) |

![Generated arithmetic, pulse and interface cells for the small HD route](compiled/small_hd_wave.svg)

![Placement and routing for the eight-bit adder](compiled/add8_wave.svg)

Each assembly report records the exact DEF, source, graph and
extracted file hashes. The [MOS check](check.py) uses the same
internal node names for tight and folded arithmetic. It first matches
the two cell netlists transistor by transistor with the external pins
fixed. The compiler check also verifies the selected library and
reconstructs the physical drive strengths from the waveform source
and the recorded ladder.

The [weak-drive route](../compile_route/evidence/routes/add8_wave_weak_place.json)
uses a different arithmetic netlist. The comparison uses
[`weak.spice`](../boost_power/weak.spice) directly. Its
[layout](compiled/add8_wave_weak_place.svg) passes both rule checks.
Use `--compiled build/surfing/compile_route/add8_wave_weak_place --name add8_wave_weak_place`
to retain the baseline adder in the same output directory.

All eight routed versions pass both rule checks and the MOS graph
comparison. Every probe reaches its intended conductor. The table
lists probe counts for the [routing options](../compile_route/README.md#choose-placement-and-recovery-options).
To compare two layouts of the same circuit, pass the route directory
and give each result a distinct `--name`.

| Circuit | Baseline | Guide changes | Placement changes | Both |
| --- | ---: | ---: | ---: | ---: |
| Small HD | [4,049](compiled/small_hd_wave.json) | [4,075](compiled/small_hd_wave_guides.json) | [4,055](compiled/small_hd_wave_place.json) | [4,055](compiled/small_hd_wave_both.json) |
| 8-bit adder | [9,694](compiled/add8_wave.json) | [9,793](compiled/add8_wave_guides.json) | [9,533](compiled/add8_wave_place.json) | [9,477](compiled/add8_wave_both.json) |

The compiler's [alternative small HD mapping](../compile_route/evidence/search/route.json)
reduces occupied area from 2,712.60 to 2,322.23 µm². Its
[82-cell layout](compiled/small_hd_wave_search.svg) passes both rule checks
with [1,035 MOS devices, 154 conductors and 3,496 probes](compiled/small_hd_wave_search.json).
Use `--name small_hd_wave_search` to keep this version separate from
the baseline.

The same command with the [reserved circuits](../../../wave-lab/reports/surfing/scale/README.md#reserved-circuits)
passes both rule checks, continuity and the MOS comparison. The
DEF checksums match the benchmark archives. The [delta circuit](compiled/delta5x3_wave.svg)
uses 126 cells with [1,126 MOS devices and 4,198 probes](compiled/delta5x3_wave.json).
The [swap circuit](compiled/swap3_wave.svg) uses 101 cells with
[888 MOS devices and 3,296 probes](compiled/swap3_wave.json).

### TX2 dot and metal 3 jog repair

The [spread TX2 dot](compiled/dot4_tx2_spread.svg) uses 387 generated
cells occupying 10,978.03 µm². The [original assembly](compiled/dot4_tx2_spread.json)
matches all 4,968 transistors and maps 25,744 probes to 761 conductors.
Default Magic reports two `met3.2` markers at the same `t72` and `t75`
corner. The nearest offsets are 145 and 275 nm. Their Euclidean distance
is 310.89 nm against the 300 nm rule. Euclidean Magic and KLayout pass.
The [pin access survey](../exit_access/README.md) examines the earlier
routing timeout separately.

The [jog repair](square.py) accepts a compiler diagnostic with only
square-distance metal 3 markers. It checks the original DEF, graph,
library and results hashes, then looks for unbranched bends that can
move without changing the three segments' total length or contact
relationships. It rejects new square-distance conflicts. The
[recorded edit](compiled/dot4_tx2_square_repairs.json) moves one `t72`
segment down 25 nm. The three segments still total 890 nm. All vias
remain fixed. The [revised masks](compiled/dot4_tx2_square.json) pass
both rule decks and repeat the net and transistor checks.

Run the following from `wave-physical`. The first assembly writes the
diagnostic and exits 1. The second writes a new DEF and GDS in a
separate directory. Keep timing results from the original SPEF with
the original DEF. The [revised extraction](compiled/dot4_tx2_square_export.json)
contains capacitance only.

```sh
out=build/surfing/exit_access/replay
mkdir -p "$out"
tar -xJf surfing/compile_route/evidence/routes/dot4_tx2_spread.tar.xz -C "$out"
route="$out/dot4_tx2_spread"
python3 -B surfing/assembly/run.py --compiled "$route" --name dot4_tx2_spread
python3 -B surfing/assembly/run.py --compiled "$route" --name dot4_tx2_square \
    --jog-from build/surfing/assembly/dot4_tx2_spread
cmp build/surfing/assembly/dot4_tx2_square/repairs.json \
    surfing/assembly/compiled/dot4_tx2_square_repairs.json
```

### Check cells and power before routing

The [placement check](placed.py) reads `placed.def` from a physical
run with a power grid. It checks cell geometry and row boundaries with
Magic and measures widths and gaps on 11 conductor and cut layers in
KLayout. Each signal terminal must still be isolated from every other
terminal. Each supply must form one continuous conductor reaching
every cell. Signal routes, transistor extraction and timing are outside
this check.

From `wave-physical`, use the same route directory as above. Add
`--keep-gds` to retain the layout with only power connected.

```sh
python3 -B surfing/assembly/placed.py "$route"
```

Both the [small HD](placed/small_hd_wave.json) and
[adder](placed/add8_wave.json) placements pass. The
[folded 2×2 placement](placed/cut2_folded.json) covers 1,548 cells and
43,912.12 µm². The checker locates 9,082 isolated signal terminals and
1,548 pins per supply in 22,594 probes. Magic reports zero errors on
the placement. Its [signal-routing attempt](../compact_route/diagnostics/cut2_folded.json)
stopped with shorts and spacing errors, so there is no complete mask
result for that tile.

## Dot and tile comparison

The [packed dot](pack134.json) passes
both mask checks without capacitor placeholders. The [earlier dot](dot4.json)
and [2×2 tile](tile.json) include capacitor sites. The tile uses
[repaired routing guides](../compact_repairs/README.md). All three use the
[480 nm cell library](../autocell/README.md).

| Measured quantity | `dot4_pack134` | `dot4_tight` | `cut2_guide` |
| --- | ---: | ---: | ---: |
| Generated cells | 387 | 387 | 1,548 |
| Capacitor placeholders | 0 | 28 | 112 |
| Total cell footprint including placeholders (µm²) | 12,844.82 | 13,207.67 | 52,830.67 |
| Drawn MOS devices | 4,968 | 4,968 | 19,872 |
| Named conductors including VDD and VSS | 761 | 761 | 2,968 |
| Port and instance terminals | 3,062 | 3,146 | 12,514 |
| Terminal and route probes | 25,229 | 25,152 | 103,915 |
| Opens / shorts / missing probes | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| Magic errors before row assembly | 1,234 | 1,084 | 4,335 |
| Magic errors after row assembly | 0 | 0 | 0 |
| KLayout markers after row assembly | 0 | 0 | 0 |

The drawings show the placement and the routed wire segments on the
same scale within each panel. Open the SVGs to zoom into the rows.

![Packed dot using 24 rows in a 154 µm square die](pack134.svg)

![One dot with local transmitters and timing tree](dot4.svg)

![Four mirrored dots sharing their boundary inputs](tile.svg)

In the two padded layouts yellow rectangles reserve 362.85 µm² per dot.
Each has the power
rails and signal landing from its LEF. The intended 500.54 fF per dot
of lumped padding is absent from the masks. The extracted deck includes
the parasitic capacitance of the landing and wire. It omits distributed
wire resistance and any unimplemented capacitor device. These checks
therefore establish transistor and wiring connectivity. Timing with
the intended padding, package-level supply access, current capacity,
density, antenna compliance and foundry signoff need separate evidence.

## Dots without capacitor placeholders

### Folded dot

The [folded route](../compact_route/folded/dot4_folded.json) places
387 cells in **10,978.03 µm²**, 14.5% less cell area than the first
packed dot. The [assembled GDS](folded.json) connects all 3,062
terminals to the expected 761 conductors. Its 4,968 MOS devices match
the original arithmetic circuit. The [Magic extraction](folded_export.json)
contains 38,250 nonzero capacitors. The separate
[640 ps timing run](../folded_rc/evidence/routed_tt640.json) uses the
routed SPEF and individual cell models. At this period the
[flat extraction](../rc_crosscheck/TIMING.md#where-the-640-ps-checks-differ)
fails recovery on pair 92 and misses one early read.

![Five folded arithmetic masters in the packed dot](folded.svg)

KLayout and Euclidean Magic each report zero errors. The default
square-distance Magic check reports two metal 3 markers between
`t157` and `t82`. The nearest offsets are 150 and 290 nm, giving
326.50 nm Euclidean clearance. The original DEF and both check results
remain available. To reproduce after generating the folded library and
routing the folded dot, run these commands from `wave-physical`.
The mask check returns status 1 for the two markers.

```sh
route=build/surfing/compact_route/dot4_folded
cells=build/surfing/cell_shrink/folded
python3 -B surfing/assembly/run.py --padfree --name folded --route "$route" --folded "$cells"
python3 -B surfing/assembly/export.py --name folded --route "$route"
fix=build/surfing/square/dot4_folded
python3 -B surfing/assembly/square.py "$route" --assembly
python3 -B surfing/assembly/run.py --padfree --name folded_square --route "$fix" --folded "$cells"
python3 -B surfing/assembly/export.py --name folded_square --route "$fix"
```

The [corner repair](square.py) writes a separate DEF and
[edit report](folded_repair.json) to `build/surfing/square/dot4_folded/`.
It looks for an unbranched three-segment bend and shifts its middle
segment on the 5 nm manufacturing grid, by at most 150 nm. The move
must preserve endpoint connectivity and total Manhattan length.
It rejects edits that introduce another square-distance conflict.
Here a 10 nm downward shift puts the gap at 300 nm. The [revised
layout](folded_square.svg) passes [both mask checks](folded_square.json)
and all 25,867 connectivity probes. Its [new extraction](folded_square_export.json)
has 0.00050 fF more summed capacitance. Timing measured on the earlier
DEF applies only to those earlier wires.

### Packed dot

The [134 µm nominal core](../pack_rows/README.md) fits the 387
active cells into 24 rows. Every generated transistor matches the
placed schematic. Each supply forms one connected island. In the
separate [640 ps timing test](../pack_rows/evidence/tt640.json),
`n139` at `xg188/bf` fails recovery at 0.36949 V against a 0.18 V
limit even though all six sums match. The [690 ps run](../pack_rows/evidence/tt690.json)
passes by only 0.24 mV. These tests use the cell models and SPEF.

After routing the packed dot, run these commands from
`wave-physical` to reproduce its
[mask checks](pack134.json) and [flat netlist](pack134_export.json).

```sh
route=build/surfing/compact_route/dot4_pack134
python3 -B surfing/assembly/run.py --padfree --name pack134 --route "$route"
python3 -B surfing/assembly/export.py --name pack134 --route "$route"
```

The output directory `build/surfing/assembly/pack134/` includes
`pack134.gds`, `pack134.ports.spice` and `flat.inc`. The two netlists
contain the same 37,197 nonzero capacitances.

For the separate [guide reroute](../pack_rows/dot4_pack134_guide.json),
replace `pack134` with `pack134_guide` throughout those commands.
The [revised wiring](pack134_guide.svg) also passes
[both mask checks](pack134_guide.json). It gives 25,538 continuity
probes and [37,140 nonzero capacitances](pack134_guide_export.json)
on the same placement. The separate
[640 ps reroute test](../pack_rows/evidence/guide_tt640.json) still
fails recovery, with 0.42439 V at `xg188/bf`.

### Original placement

The [pad-free route](../padfree/dot4_padfree.json) retains all 387
generated instances and removes all 28 capacitor sites and landings.
The [assembled masks](padfree.json) use 12,844.82 µm² of cells. All
25,107 probes, including the 3,062 terminals, reach the expected 761
conductors. Both supplies reach every cell. The checks bind each
terminal and each physical cell type in `graph.json` to the routed DEF,
then match all 4,968 extracted transistors to the selected masters.

![Placement and routes without capacitor placeholders](padfree.svg)

Magic reports **two square-distance markers** on metal 3 between
`p0_2_l3` and `t145`. The nearest offsets are 145 and 270 nm. Their
Euclidean distance is 306.47 nm against a 300 nm minimum. Magic with
Euclidean distance and KLayout both return zero markers. The assembly
retains the original metal shapes and records both Magic results.

After [routing the pad-free dot](../padfree/README.md), run these
commands separately from `wave-physical`. The first returns status 1
after writing the report for this square-distance exception.

```sh
python3 -B surfing/assembly/run.py --padfree
python3 -B surfing/assembly/export.py
```

The [exporter](export.py) uses the MOS graph match to name internal
nodes and verifies the ported netlist again. It writes two alternatives
to `build/surfing/assembly/padfree/`. Both use dimensions in micrometres
and retain [34,690 nonzero capacitances](padfree_export.json).

- `padfree.ports.spice` exposes `clear clk d0 … d31 q0 … q9 vdd vss`
  in that order, using the SKY130A transistor subcircuits.
- `flat.inc` uses the BSIM4 cards prepared by
  [`surfing.tile.shared.stage`](../tile/shared.py) and maps VSS to node
  `0`. Include it at top level with `scale=1u`, supplies and stimuli.

The Magic extraction covers the complete masks without distributed
wire resistance. Keep it separate from the [pad-free timing
results](../padfree/README.md), which use individual cell extractions
and the routed SPEF. Adding either to this deck counts devices or
capacitances twice.

## What changes at the row boundaries

The [DEF reader](geometry.py) preserves signal and supply endpoints,
zero extensions, patch rectangles, technology vias, generated power
via arrays and boundary-pin shapes in nanometres. It checks the
double-height sites, orientation, occupancy and rail polarity. The
[assembler](assemble.py) applies the corresponding transforms to the
GDS masters, including each labelled pin centre. Simply overlaying
the cells leaves independently spaced row contacts, narrow well
notches and local interconnect spacing errors.

Three assembly operations address those boundaries without moving
a signal route or changing a transistor.

1. Replace the row-boundary contacts with one 330 nm wide local
   interconnect strip under each supply rail. Centre one `mcon` cut
   on every 460 nm site. The packed dot has 25 rails, the earlier
   dot has 29 and the tile has 61. If an M1 rail extends past the
   sites, require a matching 1.60 µm landing and all five via cuts.
   Keep the full routed metal and limit the contact grid to the sites.
2. Align the well edge to the tallest PMOS rows, extending the well
   2.99 µm to either side of VDD over occupied columns. Close horizontal
   gaps up to 1.27 µm. Reject any added well crossing active silicon.
3. Join matching implant masks across horizontal gaps up to 380 nm.
   The fill must stay clear of active silicon and the opposite implant.
   The folded design also needs eight diagonal N+ implant bridges.
   Each bridge covers the facing corners with 380 nm of overlap on
   each side.

### Folded arithmetic cells

Some [folded cells](../cell_shrink/folded.json) place a second row of
NMOS devices beside the PMOS row. A full-width well would cover those
devices. With `--folded DIR`, the [well filler](wells.py) keeps the
original well mask under every placed cell. It fills only empty sites
and trims projections narrower than 840 nm. A one-site gap between
facing upper NMOS rows would otherwise leave a 460 nm well finger.

The [pair check](pairs.py) combines the five revised arithmetic cells
with all thirteen control masters. It tests every ordered pair with each
cell mirrored or direct and a gap of zero to three sites. All
[5,184 combinations](folded_pairs.json) pass the selected KLayout
checks for well width and isolation, PMOS enclosure and NMOS spacing.
The filler trims 900 of these patterns. The full routed design also
needs the remaining mask and connectivity checks.

After generating the standard masters, run the folded library generator
and the pair check from `wave-physical`. The result goes to
`build/surfing/assembly/folded/pairs.json`.

```sh
python3 -B surfing/cell_shrink/fold.py
mkdir -p build/surfing/assembly/folded
(
  root="$PWD"
  cd build/surfing/assembly/folded || exit
  ASSEMBLY_FOLDED="$root/build/surfing/cell_shrink/folded" \
    klayout -b -r "$root/surfing/assembly/pairs.py"
)
```

### Connectivity

The assembly keeps terminal positions separately from labels. The
[continuity check](continuity.py) reads back the flat GDS and traces
local interconnect, metal 1 through metal 5 and their contact cuts by
geometric overlap. It probes every transformed pin, boundary pin and
route rectangle. All probes on a named net must reach one conductor,
and different nets must reach different conductors. Both supply nets
reach every instance. The [MOS comparison](check.py) fixes those
external names and matches the full Magic extraction against the
placed master netlists. It allows source/drain exchange and combines
only equivalent parallel fingers.

## Mixed-height register banks

### Compiled circuits

The [registered small HD layout](compiled/small_hd_wave_reg.svg) and
[registered adder](compiled/add8_wave_reg.svg) place public HD cells in
2.72 µm rows beside the 5.44 µm generated cells. Both assembled layouts
match the routed nets and the complete transistor graph. Each power
net forms one island. KLayout and Euclidean Magic report zero markers
on each GDS. **Default square-distance Magic fails on both.**

| Circuit | Cells | MOS devices | Probes | Magic error regions | Boxes matching isolated cells | Additional boxes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Small HD](compiled/small_hd_wave_reg.json) | 196 | 3,392 | 6,618 | 1,858 | 4,648 | [28](compiled/small_hd_wave_reg_access.json) |
| [8-bit adder](compiled/add8_wave_reg.json) | 313 | 3,964 | 11,461 | 1,306 | 3,227 | [30](compiled/add8_wave_reg_access.json) |

The cell counts cover the wired design. Empty HD sites in each GDS
also contain 96 well taps and 522 or 751 fillers respectively. Magic
reports a repeated cell boundary for the separated HD bands.

The [replay](access.py) compares the same GDS with the eight pinned HD
masters in all four orientations, using both distance settings. One
Magic region can contain several marked boxes. The additional boxes
are local-interconnect and metal 1 spacing checks within 270 nm of
routed contact cuts. Neither circuit has a latch-up marker. The
replay records every extra box and its nearest cut without waiving
any rule.

From `wave-physical`, use the [small HD route](../compile_io/evidence/routes/small_hd_wave.json)
or the [adder route](../compile_io/evidence/routes/add8_wave.json).
Run each command separately. The assembly exits 1 after writing the
square-distance diagnostic and the extracted transistor netlist.
The replay writes `access.json` beside the GDS. These mixed designs
use the standard cells' model names and skip the shared-model
`flat.inc` export.

```sh
python3 -B surfing/assembly/hd.py
route=build/surfing/compile_io/small_hd_wave
python3 -B surfing/assembly/run.py --compiled "$route" --registered
python3 -B surfing/assembly/access.py "$route"
```

### RV32 execution block and metal 2 hole repair

The [registered execution block](compiled/rv32_surf_operation_reg.svg)
has 1,864 wired cells, 405 additional well taps and 4,336 fillers.
The [original masks](compiled/rv32_surf_operation_reg.json) match
21,898 transistors and 3,091 named nets. Both rule decks flag a void
between a routed wire and a cell pin on `n1040`. The 305 × 370 nm hole
has area 0.11285 µm², below the 0.14 µm² minimum for metal 2.
The detailed router reported zero violations on this
[DEF](../compile_io/evidence/routes/rv32_exec.json).

Use `--fill-from` with an original compiled assembly directory to
write a separate DEF and mask view. The [repair](holes.py) considers
only enclosed rectangular holes below the area limit. It requires
one connected polygon around the hole, an unbroken 70 nm metal
collar, one named signal and a routed anchor on the patch. The
140 nm margin around the hole must be clear of vias on both sides
of metal 2. The command fails if no candidate exists or any
candidate fails these checks.

The [edit record](compiled/rv32_exec_filled_repairs.json) binds one
rectangle to the original and revised DEF hashes. The assembler
parses the revised DEF again, checks every segment, via and pin,
then compares the polygons on all 28 layers of both GDS files. The
[only difference](compiled/rv32_exec_filled_delta.txt) is 112,850 nm²
of added metal 2.

![Metal 2 masks and via cuts at the repaired hole](compiled/rv32_exec_filled_detail.svg)

The [revised layout](compiled/rv32_exec_filled.json) matches the
same transistor graph. All 87,192 probes pass and each supply forms
one island. KLayout reports zero markers across 381 categories.
The [Euclidean Magic replay](compiled/rv32_exec_filled_access.json)
also reports zero markers.

**Default Magic still fails.** Its error count drops from 5,225 to
5,224 regions. Of its 13,062 listed boxes, 12,952 match isolated HD
cells. The remaining 110 concern local interconnect and metal 1.
All lie within 270 nm of routed contact cuts. Keep the original
timing results with the original route. The new metal can change
parasitics even though all endpoints and 15,266 routed vias stay fixed.

From `wave-physical`, unpack the [route archive](../compile_io/evidence/routes/rv32_exec.tar.xz)
and run each command separately. Both assemblies exit 1 for unresolved
default Magic checks. The revised DEF, `repairs.json` and the first
repair's mask comparison in `repair.svg` stay beside the revised GDS.

```sh
scratch=$(mktemp -d /dev/shm/assembly.XXXXXX)
tar -xJf surfing/compile_io/evidence/routes/rv32_exec.tar.xz -C "$scratch"
route="$scratch/rv32_exec"
masks="$scratch/masks"
python3 -B surfing/assembly/hd.py
python3 -B surfing/assembly/run.py --registered --compiled "$route" --out "$masks"
python3 -B surfing/assembly/run.py --registered --compiled "$route" --out "$masks" \
  --name rv32_exec_filled --fill-from "$masks/rv32_surf_operation_reg"
python3 -B surfing/assembly/access.py "$route" --name rv32_exec_filled \
  --folder "$masks/rv32_exec_filled"
```

### Registered dot and split banks

The [registered dot](../registered_route/dot4_reg.json) adds 131
standard cells in 2.72 µm rows adjacent to the 5.44 µm generated
rows. It retains the 28 capacitor placeholders. In this [mixed
assembly](mixed.svg), the [extraction](mixed.json) matches all 7,794
MOS devices and 892 named nets, with no open or short among 28,671
probes. KLayout reports zero markers. **Magic still fails** with
2,840 error regions. Magic also reports a repeated cell boundary
when reading the disjoint HD bands.

To separate local cell rules from row interactions, [compare](banks.py)
each reported rule and rectangle with the same latch and flip-flop
masks read back in isolation in the placed orientation. Of 6,770 boxes,
6,174 match exactly. The remaining 596 include 574 latch-up checks,
12 metal 1 spacing checks and 10 local-interconnect checks. This
comparison leaves all original markers in the result.

A separate [placement fixture](bank_sites.json) tests 352 register
and clock cells in split banks with 422 taps and 3,542 fillers.
All [13,068 boxes](banks.json) match isolated HD cells. This fixture
excludes signal routes and generated arithmetic rows.

From `wave-physical`, fetch the [pinned HD sources](hd.sha256) and
check the bank fixture. After [routing the registered dot](../registered_route/README.md),
the last command reproduces the mixed-row diagnostic and exits 1.

```sh
python3 -B surfing/assembly/hd.py
python3 -B surfing/assembly/banks.py
python3 -B surfing/assembly/run.py --registered --name mixed --route build/surfing/registered_route/dot4_reg
```

## Why the guide route matters

The [earlier tile route](../compact_route/cut2_tx2.json) has two
Magic spacing markers at a single diagonal metal 3 corner between
`n862` and `t865`. The nearest offsets are 145 and 280 nm. Each falls
below 300 nm, while the Euclidean distance is 315.32 nm. The
[metal 3 replay](corners.json) isolates all third-metal rectangles,
including via landings, and checks both distance settings in Magic.

| Route | Square markers | Euclidean markers |
| --- | ---: | ---: |
| `dot4_tight` | 0 | 0 |
| `cut2_tx2` | 2 | 0 |
| `cut2_guide` | 0 | 0 |

The tile above uses the separate `cut2_guide` DEF throughout. OpenROAD
generated its wires from the repaired guides. The assembly makes no
local edits to the metal 3 corner.

## Reproduce

From `wave-physical`, check the saved summaries, route hashes and parser
fixtures with Python 3.10+.

```sh
python3 -B -m unittest discover -s surfing/assembly
```

For a fresh build, follow the [cell setup](../layout/README.md#rebuild-and-check)
and [route a dot with regenerated masters](../compact_route/README.md#generate-the-cells-and-route-a-dot).
For the tile, also [route four local dots](../compact_route/README.md#route-four-local-dots-together)
and [apply the guide repair](../compact_repairs/README.md#reproduce-the-comparison).
Use the same `SKY130HD` environment as OpenROAD. The checks require
the `sky130hd.tlef` used by the route.

```sh
python3 -B surfing/assembly/run.py
python3 -B surfing/assembly/run.py --tile
python3 -B surfing/assembly/corners.py
```

The runs use `build/surfing/compact_route/dot4_tight_cells/` for the
generated masters. Pass `--library DIR` or `--route DIR` to change the
library or routed DEF directory. Select an output root with `--out DIR`.
The default output is `build/surfing/assembly/{dot4,tile}/`. Open
`dot4.gds` or `tile.gds` with the matching `.lyrdb` to inspect the
assembled masks. The directory also contains the raw and final Magic
logs, a flat `.spice` extraction, terminal positions, per-net continuity
results, spacing measurements, an SVG and the summary JSON. The flat
extraction has internal net labels and no subcircuit port list.

The [verification driver](run.py) runs Magic `drc(full)` and the same
KLayout rule expressions used for the generated cells. On the flat
assembly it selects 32 µm tiles with 6 µm borders instead of hierarchical
processing. The generated `tiled.lydrc` records the execution settings.
The [corner comparison](corners.py) reads all three routed DEFs and
writes `build/surfing/assembly/corners.json`.
