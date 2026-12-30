# Route the launch and capture circuits with the generated dot

Measure the complete signal routes from the input latches through the
generated arithmetic and out to the capture flops. The launch bank,
receivers and pulse ladder run from one primary clock port. The HD cells
come from the [powered interface](../readout/routed.py). The arithmetic,
transmitters, receivers and pulse cells use [generated layouts](../autocell/README.md).
The tight layouts include proxy footprints for the capacitor pads.
The folded layouts omit those capacitors.

## Reproduce the dot

Start in `wave-physical` with the [OpenROAD environment](../../route/README.md).
First [generate and route `dot4_tight`](../compact_route/README.md). Keep
its directory under `build/surfing/compact_route`. Choose a fresh name for
each registered routing attempt.

```sh
python3 -B surfing/registered_route/run.py dot4_reg
```

The command locks the physical queue, checks the fixed placement and
rail clearances, routes the signals and extracts interconnect with
OpenRCX. A successful run writes `build/surfing/registered_route/dot4_reg/audit.json`.
Use `--inputs-only` to inspect the graph, LEF and Tcl. Use `--place-only`
to check sites and pin access clearances before signal routing.

The [placement algorithm](PLACEMENT.md) keeps the custom rows and inserts
six single-height launch rows below them and four capture rows above.
Each clock arm drives eight low-transparent latches. It pairs corresponding
four-bit groups of the two operands. Inverting two successive stages
after each latch preserves the data polarity at the transmitter.
The three groups of capture clocks compensate for the different output
arrival times. The dot has 32 external data wires, ten output wires,
a primary clock and a receiver clear. The clock port is an internal
on-die feed. The upstream clock source and package wiring are outside
the routed block.

## Interpret the physical results

The [registered dot](dot4_reg.json) has 546 instances. Its detailed
router reports zero signal violations. OpenRCX covers 885 loaded nets
and 1,730 sinks. Five spare ladder outputs have no sink. The audit
reconstructs every signal path and checks the two supply nets against
all 39 row rails and 215 via stacks through met4. The route includes
the following area components.

| Component | Area (µm²) |
| --- | ---: |
| 387 generated devices and 28 pad footprints | 13,207.67 |
| 131 HD interface cells | 2,009.43 |
| Total occupied cell area | 15,217.09 |
| Legal row area | 28,242.09 |

The primary clock drives eight buffer inputs through 64.74 fF of wire.
The largest transmitter output wire is 15.23 fF and the largest internal
logic wire is 17.15 fF. `interface.nets` records the driver, total wire
capacitance, coupled portion and resistance to each sink. The numbers
exclude transistor gate capacitance. Use the [registered SPICE bench](../readout/registered.py)
to evaluate timing with the device models and distributed interconnect.
The routing Liberty file supplies only cell areas and signal directions.

The detailed router checks the LEF pin and obstruction views. This
measurement omits filler, full-block well and implant completion, and
power integrity. It does not certify a manufactured register interface.

## Reproduce the 2×2 boundary

First [route four local dots](../compact_route/README.md#route-four-local-dots-together)
as `cut2_tx2`. The new boundary shares 64 launch channels across the
four local kernels and provides 40 output flops. The input inverter
moves before the latch so that one large inverter can drive both
transmitters. The [tile netlist](../readout/reg_tile.py) instantiates
a spine driver and capture branches per kernel.

```sh
python3 -B surfing/registered_route/run.py tile_reg --source cut2_tx2 --guides --leaf-guides
```

The optional [guide repair](../compact_repairs/README.md) shortens
detours on generated data rails before detailed routing. It preserves
HD pin access routes. The optional `--leaf-guides` pass also considers
shorter timing-tree paths if they retain terminal access and stay
within the available tracks. Check `repairs.json` for the affected wires.
The tile uses internal met3 feeds for operands and clock. The measured
loads start at these ports. Include upstream distribution when comparing
full system timing.

The [tight tile](tile_reg.json) has 1,984 instances in 70 rows.
The 324 HD cells add 5,014.81 µm² to the 52,830.67 µm² of generated
cells and pad footprints. The occupied area is 57,845.48 µm² and
the row area is 113,666.52 µm². Nine guide changes precede the
detailed route. The audit covers all 3,270 loaded signal nets,
6,656 sinks and 71 power rails. The primary clock sees 162.30 fF
of wire load across 24 clock-buffer inputs.

## Route the folded tile

The [folded tile trial](../compact_route/diagnostics/cut2_folded.json)
did not complete routing. To try the registered layout independently,
start from the extracted [folded dot](../compact_route/README.md#route-the-folded-dot-without-padding-capacitors)
and generate the four-dot placement template in a separate directory.

```sh
python3 -B -m surfing.compact_route.repeat cut2_folded_placement --source dot4_folded --place-only
python3 -B surfing/registered_route/run.py tile_folded_reg --source cut2_folded_placement --split --spares --edge-grid --guides --leaf-guides
```

`--split` gives bits 0–1 and 2–3 of each dot separate early capture
drivers. This adds four HD cells and four clock-port loads. Check
capture time relative to the routed data with the
[registered bench](../readout/registered.py). A change in input load
or clock slew can change the setup and hold margins.

`--spares` adds one `clkinv_2` input to each of the 24 capture-clock
leaves. These loads slow the shortest edges at the fast corner.
The 24 inverter outputs have no sinks, so they have no SPEF wire
records. The input wires, cell area and transistors all count.
The audit verifies the driver and sink names on every loaded branch.

`--edge-grid` widens the met4 and met5 power stripes to 3.2 µm and
extends them to opposite edges of the die. The audit checks both
ends and the via4 arrays at each same-supply crossing. A system using
these edge feeds must connect its supply mesh to the exposed stripe
ends. The layout alone provides no bound on supply drop.

To check the perimeter geometry without routing the signal nets, use
the folded dot as the source from `wave-physical`.

```sh
python3 -B surfing/registered_route/run.py dot4_folded_grid_check --source dot4_folded --edge-grid --place-only
```

The command writes `grid.json` beside the placed DEF. The
[placed dot](folded_grid.json) exposes both ends of four VDD
met4 stripes and five VDD met5 stripes. The 20 crossings contain
80 via4 cuts. The five met4 and six met5 VSS stripes have 120 cuts.
