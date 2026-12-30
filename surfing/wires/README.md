# Measure interconnect on the pulse tile

Route the same devices and connections used by the
[transistor-level tile](../tile/run.py) and extract a signal SPEF for
ngspice. The 2×2 graph has 1,936 dual-rail data gates, 64 transmitters,
40 receivers, 68 pulse shapers, 848 inverters and 308 padding loads.
Each gate has a true output and a false output. The timing tree is already
part of this circuit, so the router does not synthesize a clock tree.

## Run a placement

Start in `wave-physical` with the [OpenROAD environment](../../route/README.md).
Set `SKY130HD` to an absolute path. Choose a fresh name under
`build/surfing/wires/` for each run. The launcher takes `build/route.lock`
for OpenROAD and requests two threads. The following commands compare a
free placement with four fixed timing chains at identical site dimensions.

```sh
python3 -B surfing/wires/build.py --name grouped --by-output --wn .95 --wide
python3 -B surfing/wires/build.py --name spines --by-output --wn .95 --wide --spines
python3 -B -m unittest discover -s surfing/wires
```

`--by-output` keeps each dot product on one of the four pulse trees after
the shared transmitters. `--wn` is the timing-chain NMOS width in µm in the
SPICE source. It does not resize the routed abstract cells. Both commands
use estimates for the clock and I/O cells and synthetic met2 signal patches
on a 0.46 µm track grid. `--wide` uses the dimensions of the four
[drawn dual-rail cells](../layout/cells.lef). The default narrow estimates
predate those layouts, so compare the two placement strategies with the
same setting.

To use signal pins and metal obstructions from the drawn cells, replace
`--wide` with `--lef surfing/layout/raised.lef`. Adding
`--support surfing/layout/support.lef` also uses the drawn inverter, shaper
and boundary cells. Leave planar access to met2 enabled for these layouts.
The optional `--via-in-pin` constraint requires each met2 landing inside
the pin, which can prevent a wire from detouring around a power strap.

The met2 landings on the power rails extend 0.185 µm into each row. The input
patches need at least 0.325 µm of setback to leave 0.14 µm of spacing
where they align with those landings. The [clearance check](clearance.py)
rejects conflicting placements before detailed routing. It checks met2
rectangles adjacent to the rails against this grid's fixed met2 fills.
The original `cells.lef` and `tracks.lef` variants violate that spacing
at some placements. The raised input patches clear the landings.

Padding capacitors remain area proxies.
Each occupies an integral number of 0.46 × 5.44 µm sites, rounded up at
0.598624484 µm²/fF. This reserves space and accounts for the wire to each
load. The transistor deck provides its electrical load.

For a placement-based reassignment of the timing leaves, pass
`--regroup build/surfing/wires/grouped` with identical library, grouping
and utilization options and a fresh name. `--localize` additionally moves
cells on the existing rows using the [placement optimizer](../grouping/place.py).
A fixed-chain seed can use `--pair-taps` with `--localize` to keep the branch
inverters near each shaper.

```sh
python3 -B surfing/wires/build.py --name local_spines --by-output --wn .95 \
  --wide --regroup build/surfing/wires/spines --localize --pair-taps
```

Use `--placement-from` to replace a seed's abstract cells with the drawn
ones while keeping the logical deck, floorplan, cell rows and external
pin locations. The row legalizer accommodates changes in cell width.
For example, `--placement-from build/surfing/wires/local_spines` accepts
`--lef surfing/layout/raised.lef --support surfing/layout/support.lef`.

To widen selected pulse drivers, supply `--boost-from` with a completed
build directory and `--gains` with a JSON map of driven nets to total
driver counts. For example, `{"b0_0": 2}` puts two parallel pulse shapers
in one physical cell. Each count must be 2 or 3. The build inherits
the original floorplan, net assignments, and source deck. Cells can
move within a row to accommodate the new widths. Use
`--straps surfing/layout/boost.lef` to include the drawn wiring between
copies in the cell abstract. Without it, the footprint uses the summed
width of the original cells and synthetic pin patches. The original
logical cell and the replacement master appear under `cells` and
`physical_kinds` in `graph.json`. The transistor simulation must also
apply `boost` to account for every copy.

The [tree simulation](../tree/README.md) can select the gains from
extracted loads. Its report must match the exact graph and SPEF of
the source placement. To price the added cells and check their row
placements without starting a new route, run

```sh
python3 -B surfing/tree/routed.py spines --boost --tap-budget 65
python3 -B surfing/wires/build.py --name price_spines --inputs-only \
  --boost-from build/surfing/wires/spines \
  --gains build/surfing/tree/spines_boost65/results.json \
  --straps surfing/layout/boost.lef
```

Repeat the second command with a new name and omit `--inputs-only`
to route the wider drivers and extract their new wires.
For single-pair transmitters, `--resize-tx` also applies the
[transmitter drive plan](../drive/tx.py) derived from the source route.
`tx_plan.json` records the original loads and `tx_drive` lists the
transmitters that need the stronger circuit on the new wires.

## Route the drawn cells on the paired placement

Run `spines`, then `local_spines`, then the command below. The
[driver plan](local_spines_gains.json) uses the tree simulation's
65 fF budget on the paired placement. It doubles three launch shapers
and seventeen branch or leaf inverters. The transmitter changes come
from the seed's extracted wire capacitance plus 2.5 fF per receiver pin.

```sh
python3 -B surfing/wires/build.py --name full_raised \
  --placement-from build/surfing/wires/local_spines \
  --lef surfing/layout/raised.lef --support surfing/layout/support.lef \
  --gains surfing/wires/local_spines_gains.json \
  --straps surfing/layout/boost.lef --resize-tx --routing-reserve .10
```

The seed uses synthetic signal pins. The new trial replaces the abstract
geometry for every data, timing and boundary cell. Each boosted driver
has one routed output with the parallel devices connected inside the
cell. Only the padding capacitor footprints remain synthetic.
The SKY130 platform reserves half the tracks in each routing layer by
default. Global routing reported congestion at that setting. The trial
uses `--routing-reserve .10` to leave 10% of the tracks in met2 through
met5 for detailed routing. The spacing rules and complete-route checks
stay in force.

The [drawn-cell route](full_raised.json) connected all 5,002 loaded nets
and 9,724 sink pins with zero router violations. It uses 190,224.94 µm²
of cells on the seed's 341,657.68 µm² of rows. Signal wires total
261.57 mm. The 95th-percentile wire capacitance on data rails rose
from 17.40 fF on the synthetic placement to 22.32 fF. The heaviest
data wire reached 69.95 fF. Recheck the pulse levels on the new wires
before reusing a drive plan estimated from the seed.

To check whether stronger data drivers and longer pulses fit on these
rows, use the extracted loads from `full_raised` to prepare a placement.

```sh
python3 -B surfing/wires/build.py --inputs-only --name physical_final \
  --placement-from build/surfing/wires/full_raised \
  --data-lef surfing/drive/raised.lef --all-tx --stretch all --routing-reserve .10
```

The [drive plan](../drive/resize.py) widens 408 data cells based on the
seed's loads. `--all-tx` gives all 64 transmitters the stronger circuit.
`--stretch all` adds a pair of inverters before each shaper's stop pin.
The placement has 3,400 cells totaling 202,038.77 µm². This area estimate
uses the new master widths. A new route and electrical simulation are
needed to measure the changed wires and pulse levels.

## Count cells before routing

Add `--inputs-only` to stop after generating the deck, LEF, Verilog,
floorplan and Tcl inputs. It writes area and connectivity to `graph.json`
without running OpenROAD. For example, from `wave-physical` run

```sh
python3 -B surfing/wires/build.py --inputs-only --name check_fanout \
  --topology fanout --by-output --wn .95 --spines \
  --lef surfing/layout/tracks.lef --support surfing/layout/support.lef
```

The [alternative graphs](../../../wave-array/surfing/optimized.py) use
`surfing/layout/alternate.lef` for multi-output transmitters and three-input
XOR gates. Each transmitter launches a different wire pair for each copy.
`--topology staggered` shares logic across dot products and therefore
requires the default level grouping on a tile.

| Tile topology | Dual-rail gates | Taps per chain, including launch | Cell area (µm²) |
| --- | ---: | ---: | ---: |
| Original | 1,936 | 17 | 189,822.05 |
| `--topology fanout` | 1,524 | 15 | 157,451.01 |
| `--topology fused` | 1,028 | 12 | 113,869.21 |

All three areas include the pulse network, transmitters, receivers and
padding proxies using the same drawn cell libraries. They exclude
integration registers and wiring space. Timing and routability require
separate checks for each graph.

To route the four-output transmitters, start with fixed chains and stop
after placement. This saves `placed.def` and `placement.json` for the
local placement pass. Only the second command produces routed data.

```sh
python3 -B surfing/wires/build.py --name fanout_seed --place-only \
  --topology fanout --by-output --wn .95 --spines \
  --lef surfing/layout/raised.lef --support surfing/layout/support.lef
python3 -B surfing/wires/build.py --name fanout \
  --topology fanout --by-output --wn .95 \
  --regroup build/surfing/wires/fanout_seed --localize --pair-taps --shorten \
  --lef surfing/layout/raised.lef --support surfing/layout/support.lef \
  --routing-reserve .10
```

The `--shorten` pass gives extra weight to long wires driven by the
transmitters and the first logic levels. The optimizer uses pin spans.
The capacitance report measures the resulting routed geometry.

The [four-output route](fanout.json) connected 4,458 loaded nets and
8,364 sink pins with zero router violations. It fits on 286,925.18 µm²
of rows. Although the cells occupy less area, signal wiring totals
262.83 mm, slightly above the 261.57 mm for `full_raised`. Data-rail
wire capacitance reaches 25.11 fF at the 95th percentile and 81.77 fF
on the heaviest rail. These measurements include both true and false
rails of all four copies.

## Compare placements

The four wide placements below use the same 189,591.83 µm² of cells on
341,657.68 µm² of rows. Each routed 5,002 loaded nets with zero router
violations. The capacitances are the 95th percentile of wire load in
each net class, in fF, before adding the receiving device loads.

| Placement | Wire (mm) | Data | Chain | Shaper output | Branch | Leaf |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Free](grouped.json) | 224.13 | 20.61 | 22.56 | 19.66 | 28.46 | 32.66 |
| [Fixed chains](spines.json) | 229.41 | 22.56 | 3.38 | 45.92 | 29.45 | 33.48 |
| [Local placement](local.json) | 220.97 | 16.32 | 14.23 | 10.85 | 21.73 | 26.73 |
| [Fixed chains with paired branches](local_spines.json) | 231.56 | 17.40 | 3.32 | 10.42 | 44.51 | 29.37 |

Fixing each chain in a diagonal strip reduces the capacitance seen by
its inverters. It also leaves some shapers farther from the branches
they drive. The heaviest shaper output rises from 28.84 to 68.83 fF.
Pairing each shaper with its branch inverters brings the maximum down
to 11.55 fF. The branch inverters then drive longer wires to the leaves.
For pulse amplitude and arrival times, use the [tree simulation](../tree/routed.py)
on the individual routed networks.

## Read the results

The cell graph comes from the connected SPICE deck. Each resistor in the
nominal timing-tree wire model becomes an interconnect, retaining both
terminal names for back-annotation. The `logic.lib` file defines port
directions and area only. No Liberty timing arcs are fitted to pulse gates.

A successful run writes the following files below the named build.

| File | Contents |
| --- | --- |
| `graph.json` | Cell pins, aliases, physical signal nets, site counts and deck hash |
| `placed.def`, `routed.def` | Placement before routing and final signal geometry |
| `clearance.json` | Fixed met2 cell-edge conflicts with the power grid, in nm |
| `routed.spef` | OpenRCX resistances, ground capacitances and pairwise coupling |
| `rc.json` | Total wire capacitance in fF and largest shortest-path resistance in Ω for each net |
| `sink_r.json` | Driver-to-pin resistance in Ω, including vias |
| `branches.json` | Input alias and path resistance at each nominal timing-tree resistor destination |
| `results.json` | Area, counts, wire lengths, load distributions and SHA-256 hashes |

The [report](report.py) requires a complete detailed route, zero router
violations, matching SPEF units and an exact match of every connected
terminal to the graph. The 20 unused outputs have no external wire.
It checks each net's summed ground and coupling terms against the SPEF
total. That total includes the full coupling capacitance to each neighbor.
Adding these totals across nets counts a coupling capacitor twice.
`branches.json` divides each source's total capacitance equally among its
named wire branches. Use this split only for a reduced model. The
[distributed simulation](../extracted/network.py) uses the individual
SPEF elements and can restore signal-to-signal coupling.

Rows use SKY130's double-height site, with a met1 supply rail at each
boundary and met4/met5 straps. Signal routing uses met2 through met5.
The area reported for cells excludes the external launch clock source,
static integration registers, fillers and any chip-level power structures.
The row area includes space for wiring. The 55% target is a placement
choice and does not establish minimum area.

This is a routing experiment. OpenRCX uses one `sky130hd.rcx_rules` model
and excludes pin capacitance. Device and internal-metal loads must come
from the transistor model. The router skips some `LEF58_ENCLOSURE` rules
without `CUTCLASS`. A clean router count leaves full-chip DRC, antenna,
power integrity, LVS and process variation of the interconnect unverified.
