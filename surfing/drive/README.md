# Drive long dual-rail connections

A 70 fF load on the extracted `sbuf` reaches only 41% of supply without
assist at TT. With data 30 ps ahead of the assist, it reaches 83%. A
[stronger buffer](strong.spice) reaches full swing in both cases. The
[connected test](../extracted/README.md) applies these changes to two
paths of the tile using the original routed wires.

The [transmitter and buffer tests](transmitters.md) follow launch pulses
through the first AND gates. A stronger output stage repairs weak launch
rails. A longer buffer pulse can increase the time both inputs of a gate
are high.

## Choose the output devices

The [sizing rule](resize.py) adds 2.5 fF per sink to each rail's total
wire capacitance and uses the larger of the two loads. The estimate
approximates a buffer input. It is used only to pick the cell. In the
transient the MOS devices load the wire directly.

| Estimated load | Output inverter copies per rail |
| --- | ---: |
| Below 17 fF | 1 |
| 17 through 30 fF | 2 |
| Over 30 through 45 fF | 3 |
| Over 45 fF | 4 |

Each copy has a 1 µm NMOS and a 2 µm PMOS. The feedback inverters, keeper
and assist transistor keep their original sizes. In the stronger buffers,
two parallel 1.5 µm NMOS fingers replace the series pair whose gates were
already tied together. This discharges the larger dynamic node faster
with the same total input gate width. The reset PMOS grows from 1.5 to
2.4 µm. The other three cells keep their original evaluation stacks and
reset device.

The [drawings](draw.py) use the [original layout grid](../layout/README.md).
All twelve combinations of gate and drive strength pass Magic's full DRC
before and after GDS readback. The [device check](extract.py) compares
four-terminal transistor graphs and combines widths only for parallel
devices with matching type and channel length. The [SPICE views](sized.spice)
keep each finger's extracted junction geometry and internal capacitances.
The [LEF abstracts](sized.lef) use the same metal shapes and cell widths.
KLayout reported zero markers on a [48-cell mirrored array](layout.json)
using the [shared implant bridging rule](../layout/abut.py). This checks
those cell boundaries only.

On the [grouped route](../wires/grouped.json), 264 of 1,936 logic cells
change, adding 6,005.76 µm² of drawn area to the original 166,719.90 µm²
of data gates. The [fixed-spine route](../wires/spines.json) changes
232 and adds 5,320.10 µm². These increments exclude changes to pulse
distribution. The substitutions reuse the original signal RC and pin
locations. The wider cells need placement and routing to determine the
new wire loads and actual core dimensions.

## Place the larger cells on the raised pin grid

The [raised library](raised.lef) keeps all twelve cell widths. It moves
the input and assist pins to the [raised tracks](../layout/raised.py)
so data contacts clear the fixed power grid. Signal metal 1 stops at
least 380 nm from the row boundary and metal 2 at least 350 nm. The
metal 2 supply patches extend 185 nm from the boundary and require
140 nm of spacing. Each [raised master](raised.json) passed Magic DRC
before and after GDS readback and with the metal 3 pin-access test.
All four-terminal transistor graphs matched. KLayout reported zero
markers on the 48-cell mirrored array.

The [sizing plan](raised_plan.json) for the [source route](../wires/full_raised.json)
selects 408 larger gates, including 196 buffers, 95 ANDs, 65 XORs and
52 majority gates. The drawn data gate area rises from 166,719.90 to
176,173.96 µm². These numbers exclude the transmitters and pulse tree.
Transmitter changes
are [priced separately](transmitters.md). The plan uses the source
wires. The larger cells have no post-route pulse result here. The
estimated loads for gates 996 and 762 are 74.95 and 72.86 fF, above
the 70 fF limit of the original-pin sweep below.

Once the new cells are placed, `graph.json` records each changed
instance's strength under `data_drive`. The [deck builder](resize.py)
checks the LEF digest and physical cell names. It keeps the placed
strengths even when a new wire crosses a capacitance threshold.
`--resize-extracted` uses the [raised models](raised.spice) as
`raised_sized.spice` for those placements. Tests that substitute
stronger devices on the original wires keep the original
[extracted models](sized.spice).

## Measure pulse quality

The [load test](sweep_load.py) drives one simultaneous input pattern per
operation, `sbuf 0`, `sand 00`, `sxor 00` and `smaj 100`. Each gate drives
the same lumped load on both rails. One unassisted pulse primes the
circuit. The next three repeat the pattern with assist off, data early
and data late. Phase is data rise minus assist rise at half supply.
[Results](results.json) include the stimulus widths, ramp durations,
voltage, temperature, timestep, deck hashes and every sample.

The table counts passing cases out of 48 per circuit and corner. It
covers four operations at 17, 30, 45 and 70 fF under those three settings.
The two control sweeps also include 6 and 11 fF. A valid pulse crosses
half supply once in each direction on the expected rail, reaches 90%
and leaves the opposite rail below half supply. Both outputs must return
below 10% and all dynamic and reset nodes must return above 90% in the slot.
The last column gives the longest sampled recovery from input rise for
the stronger extracted cells.

| Corner | Period (ps) | Early / late phase (ps) | Original schematic | Original layout | Strong schematic | Strong layout | Recovery (ps) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| TT | 1000 | −30 / 60 | 20 | 26 | 48 | 48 | 584.5 |
| FF | 700 | −20 / 40 | 16 | 22 | 48 | 48 | 373.4 |
| SS | 3000 | −88 / 177 | 24 | 24 | 48 | 48 | 1879.7 |

At TT with 70 fF, the extracted stronger buffer's half-supply delay
falls from 100.62 ps unassisted to 93.91 ps for early data and 87.79 ps
for late data. The 90 ps input spread contracts to 83.88 ps. The
corresponding output widths are 251.49, 271.72 and 259.20 ps. This
two-point correction measures one stage with ideal inputs. Independent
input skew, repeated pulses through a chain and local variation can
change the margin.

## Reproduce

Run from `wave-physical`. Offline checks use Python 3.10+ and the saved
measurements.

```sh
python3 -B -m unittest discover -s surfing/drive
```

To regenerate the drawings, follow the [layout setup](../layout/README.md#rebuild-and-check).
The extraction writes GDS, LEF, SPICE and DRC reports to
`build/surfing/drive/draw/`.

```sh
python3 -B surfing/drive/extract.py
cmp surfing/drive/layout.json build/surfing/drive/draw/layout.json
cmp surfing/drive/sized.spice build/surfing/drive/draw/sized.spice
cmp surfing/drive/sized.lef build/surfing/drive/draw/sized.lef
```

For the transistor sweep, use the [ngspice setup](../README.md#reproduce).
Prepare the [two routes](../wires/README.md#run-a-placement) for the area
comparison. The sweep itself needs only the saved SPICE views. The
report writes `build/surfing/drive/results.json`. Rebuilding a route can
change the timestamp in the SPEF hash.

```sh
python3 -B surfing/drive/sweep_load.py
python3 -B surfing/drive/report.py build/surfing/wires/grouped build/surfing/wires/spines
```

To rebuild the raised cells, use the same layout tools and prepare the
[raised route](../wires/README.md#route-the-drawn-cells-on-the-paired-placement).
Only the last command needs the route. The layout command writes to
`build/surfing/drive/raised/`. The access test adds a via to metal 3
and a landing at every signal pin. Extraction uses the cell without
these test structures.

```sh
python3 -B surfing/drive/raised.py
cmp surfing/drive/raised.lef build/surfing/drive/raised/raised.lef
cmp surfing/drive/raised.spice build/surfing/drive/raised/raised.spice
cmp surfing/drive/raised.json build/surfing/drive/raised/raised.json
python3 -B surfing/drive/raised.py --price build/surfing/wires/full_raised
```
