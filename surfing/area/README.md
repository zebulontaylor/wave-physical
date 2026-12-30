# Cell area of the surfing tile

The [synchronous 2×2 tile](../sync/registered.py) uses an estimated **192,113 µm²**
of cells before fillers. Summing the [drawn arithmetic cells](../layout/cells.lef)
alone gives 166,720 µm². Almost half of that goes to the 984 relays that
copy inputs or equalize logic depth. The [matching registered reference](../../../wave-lab/reports/calibration/README.md)
uses 10,453 µm² including its clock tree and 60 midpoint registers.

## Compare equal interfaces

Every tile in the table accepts 64 bits and returns 40. These numbers cover
cell footprints. Core whitespace and metal tracks do not add to a sum of
pre-filler cell areas. The surfing estimates combine measured cell dimensions
with a proxy for 308 balancing capacitors. The reference numbers come from
complete routes. The [recount](results.json) multiplies each routed instance
count by its SKY130 HD LEF area and reproduces each OpenROAD total rounded
to the nearest µm².

| Tile | Area (µm²) | Synchronous surfing / tile |
| --- | ---: | ---: |
| Registered `compact_cut15` | 10,452.52 | 18.38× |
| Fixed-delay `tile_cm3100` | 12,075.33 | 15.91× |
| Fixed-delay `tile_cm2700` | 12,270.52 | 15.66× |
| Surfing with single-ended input and output flops | 192,113.00 | 1.00× |

The [calibration hardware](../../../wave-lab/reports/calibration/README.md#clock-and-area-accounting)
for the fixed-delay waves adds 315 µm² for the sensor, 1,027 µm² for the
controller and 164 µm² for the bridge. Including those standalone routes
gives 13,581 and 13,777 µm². The surfing decks use an external clock
and clear input. They have no measured calibration circuit. The comparisons
exclude off-block clock generation, integration wiring, tags and queues.

## Where the area goes

[The counter](count.py) expands each top-level transistor subcircuit with
its actual parameters. It checks every transmitter, data cell and receiver
against the [arithmetic graph](../../../wave-array/surfing/graph.py). Counts
include both rails and both polarities of MOS devices. The drawn gate
dimensions and [support cells](../layout/support.lef) use 5.44 µm rows.
The timing inverters use the footprint of the appropriate drive family.
A 0.70, 0.80 or 0.95 µm NMOS uses the narrow layout. The 2.30 and 2.40 µm
versions use the wider one.

| Component | Dot product (µm²) | Tile (µm²) |
| --- | ---: | ---: |
| AND, XOR and majority cells | 21,981.08 | 87,924.33 |
| Dual-rail relays | 17,136.44 | 78,795.57 |
| Transmitters and static receiver latches | 1,941.86 | 4,884.68 |
| Timing inverters and pulse shapers | 760.73 | 3,213.08 |
| Distribution inverters | 2,001.92 | 8,508.16 |
| Balancing capacitor proxies | 1,443.88 | 6,496.23 |
| **Held-input circuit** | **45,265.91** | **189,822.05** |
| Launch and capture flops | 840.81 | 2,082.00 |
| Local clock tree | 66.31 | 138.88 |
| **With a registered interface budget** | **46,173.03** | **192,042.93** |

The [held-input decks](../tile/run.py) contain 14,044 schematic MOS devices
for the dot and 58,728 for the tile. The register budget adds one
`dfxtp_1` per input and output bit plus the clock cells of the routed
`compact_mix1` or `tile_cm3100` with the same sink count. Grouping timing
loads by output and increasing the timing NMOS width from 0.8 to 0.95 µm
in `v1b` leaves all footprint sizes unchanged.

The [synchronous deck](../sync/registered.py) instantiates the 104 flops and
[15 local clock cells](../sync/clock.json) explicitly. Four additional
`clkdlybuf4s25_1` and four `clkbuf_4` cells delay and drive the timing chains
for another 70.07 µm². The counter charges the clock tree once. This deck
has 61,490 MOS devices, counting the HD transistor fingers separately.
Ideal padding capacitors have no MOS instances in the simulated circuit.

### Reduce the number of relays

The [alternative graphs](../../../wave-array/surfing/optimized.py) change
the order of the additions or introduce [different cells](../layout/alternate.lef).
The [variant estimates](variants.json) include the same boundary flops and
clock allowance as the original held-input circuit. The alternate decks
omit the four extra delay and driver pairs in the synchronous test.

| Graph | Tile logic levels | Tile relays | Dot product (µm²) | Tile (µm²) |
| --- | ---: | ---: | ---: | ---: |
| Original | 16 | 984 | 46,173 | 192,043 |
| Staggered products | 16 | 892 | 45,633 | 184,956 |
| Shared transmitters | 14 | 572 | 40,900 | 159,672 |
| Shared transmitters and three-input XOR | 11 | 292 | 30,005 | 116,090 |

Each shared tile transmitter drives four rail pairs. The tile needs 64
transmitters and 64 single-ended launch flops for its 256 input pairs.
The [tapered chain](../pulses/sizing.py) in the 850 ps test uses smaller
inverters for the first two pairs. These fit the same LEF footprint.
The smallest version uses 216 three-input XOR gates to compute full-adder
sums in one stage. Its cell area is 11.1 times the registered reference.
Treat this as an area experiment. At TT with a 7 fF load the [isolated
XOR history test](../fused/aperture.py) failed 16 of 65 inputs. The
[connected circuits](../optimized/run.py) need separate pulse checks.

### Capacitance and routing

The [distribution tree](../tree/tree.py) presents a load even at unused
outputs. To budget 9,981.01 fF of padding, [the estimator](estimate.py)
finds the smallest number of HD placement sites that meets each lumped
capacitance using inverter input loads from TT Liberty. At equal site count
it keeps the larger capacitance. The resulting 588 inverters would present
10,112.02 fF on 308 nets and take 6,466.20 µm². Rounding each net's allocation
to the 5.44 µm row adds 30.03 µm². This is a footprint estimate. Replacing
ideal capacitance with actual cells changes the loads and requires retiming.

The 4,000 data rails feed 6,288 input pins. Their lumped wire load totals
4,160 fF. The `wires` fields convert these and the timing loads to equivalent
track lengths and pitch times length, using `sky130hd.rc` and the technology
LEF. They use met4 for tree branches and met2 elsewhere. The
[route experiment](../wires/README.md) measures the wiring cost of placement.
The 6 fF test load on each receiver output is external to the held-input
circuit. Wire and output loads receive no dummy-cell charge.

### Check the estimate

As a geometric floor for the original held-input circuit plus flops, sum
its 68,161.04 µm of channel width, multiply by 0.15 µm channel length
and add the 104 HD flops. This gives 12,306.15 µm² even before diffusion
outside the gates, contacts, spacing, wires, padding and clock buffers.
The bound applies to these device sizes and this choice of flops.

For an independent packing comparison, `all_folded_um2` estimates every
custom circuit from the [HD measurements](hd.json). Split each transistor
into fingers no wider than those of `inv_1` (0.65 µm NMOS, 1.00 µm PMOS).
Use the larger finger count of the two polarities as the column count.
Among 50 measured HD cells with 150 nm channels and at least two columns,
the minimum, median and maximum sites per column are 0.96, 1.225 and 1.667.
Round each custom cell up to a double-height site. Keep standard cells
including dummy loads at their single-height LEF cost. These assumptions
give 97,542, 120,835 and 159,272 µm² for the tile with a register budget.
All three miss the size of the drawn layouts. Treat them as alternative
packing assumptions, never as error bars on the measured footprints.

The `adders` and `backbones` tables use the same packing comparison for
support circuits and the drawn dual-rail arithmetic footprints. The short
and extended two-bit adders use ideal pulsed inputs. `tt_ports` includes
four transmitters and three receivers. For an isolated timing chain, depths
3, 4, 10 and 11 include a final 5 fF padding load. Depths 16 and 17 feed
a separate distribution tree. `clocked_wide` uses the extended adder's
1.4 µm timing NMOS. The [GasP alternative](../gasp/chain.py) includes
injection, links, acknowledgement and drain.

## Reproduce

Run from `wave-physical` with the sibling checkouts and Python 3.10+.
The offline check regenerates the deck inventories and compares all counts,
hashes and estimates. It runs without a PDK or simulator.

```sh
python3 -B -m unittest discover -s surfing/area
python3 -B surfing/area/estimate.py
cmp surfing/area/results.json build/surfing/area/results.json
python3 -B surfing/area/variants.py
cmp surfing/area/variants.json build/surfing/area/variants.json
```

To remeasure the HD cells, use KLayout (the saved run used 0.29.8),
the [OpenROAD test platform](../../route/README.md) in `SKY130HD`, and the
[SKY130 HD GDS checkout](https://github.com/fossi-foundation/skywater-pdk-libs-sky130_fd_sc_hd/tree/9cb2d7cb8ed4619094263614039a61b6b2d22a88)
in `HDGDS`. The four matching routed netlists must be present under
`build/trials/{compact_cut15,tile_cm3100,tile_cm2700,compact_mix1}/route/`.
[The measurement script](measure_hd.py) intersects diffusion and poly in
each GDS, separates PMOS by the n-well and counts each crossing as a finger.
The saved measurements include the cell GDS hashes, netlist hashes, site
dimensions, capacitances and device geometry.

```sh
mkdir -p build/surfing/area
klayout -b -r surfing/area/measure_hd.py
cmp surfing/area/hd.json build/surfing/area/hd.json
```
