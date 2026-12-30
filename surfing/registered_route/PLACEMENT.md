# Place the launch and capture banks

[The dot placer](place.py) and [the tile placer](tile.py) fit SKY130 HD
latches, flops and drivers around the [generated arithmetic
cells](../compact_route/README.md). They preserve each dot's internal
cell positions, orientations and pulse assignments. OpenROAD routes
all nets again, including those within each dot.

Each site is 0.46 µm wide. An HD row is 2.72 µm tall and a custom row
is 5.44 µm tall. Each band starts with an upright row and alternates
upright and reflected rows. Even row counts put VSS on both outer edges
of each band.

| Layout | Sites per row | Bands from bottom to top | Row area (µm²) |
| --- | ---: | --- | ---: |
| Tight dot | 342 | 6 HD, 28 custom, 4 HD | 28,242.0864 |
| Tight tile | 721 | 4 HD, 28 custom, 6 HD, 28 custom, 4 HD | 113,666.5152 |
| Folded dot | 291 | 6 HD, 24 custom, 4 HD | 21,117.7536 |
| Folded tile | 578 | 4 HD, 24 custom, 6 HD, 24 custom, 4 HD | 79,551.2960 |

Row area includes unoccupied sites and excludes the die margins. The
placer inserts the shared launch bank at the mirror axis. It removes
four empty rows above the upper dots in the tight [tile template](../compact_route/repeat.py).
The [folded template](../pack_rows/place.py) already fits the two
24-row bands. Each folded dot has 387 active cells and no pad proxies.

## Launch and capture wiring

On the dot, each clock buffer serves the two four-bit operands of one
product. The latch clock pins face inward and the driver outputs face
outward. Each latch drives a small inverter followed by a larger inverting
driver. The placer assigns the eight bits to slots by minimizing the sum of
squared Manhattan distances from driver output patches to transmitter
inputs. Inputs enter at the bottom edge.

On the tile, the smaller inverter precedes the latch. Each input drives
two transmitters. The placer assigns whole clock groups to banks and
bits to slots within each bank. It minimizes the sum of squared wire spans
and squared distances to the farther transmitter. The 64 input ports are
on met3 next to their first inverters, inside the block. Both designs take
the clock from an internal met3 port. The upstream wires and drivers for
these ports lie outside the layout.

The folded dot has 291 sites per row. Four side-by-side banks of eight
launch bits would need 320 sites. Instead, two banks share three
columns. Each bank fills six rows of its outer column and takes two
rows of the middle column. The remaining two middle slots hold clock
drivers. The folded tile uses the same arrangement, with four pairs of
banks across its width.

Each capture clock leaf serves one or two flops. The placer groups flops
by leaf and fits them near the mean horizontal position of the corresponding
receiver outputs. Paired flops face their clock pins toward each other.
The last three bits of each dot use the longer clock branch from the
[powered interface](../readout/ROUTED.md). The tile reflects each bank
with its dot.

The [640 ps tight tile](../readout/registered-tile-640.json) misses
the 10/90% hold guard on bits 0, 10, 20 and 30. Each is the low bit
of a dot. With `--split` on the folded tile, each dot uses two
`clkbuf_4` cells for the early pairs. The placer puts `caproot0` by
the inverter for bits 0–1 and `caproot3` by the inverter for bits
2–3. This removes one inverter input from each buffer's load and adds
four inputs to the primary clock. Check the extracted clock delays
and hold margins on the new route.

Adding `--spares` to `--split` places one `clkinv_2` beside each of
the 24 capture clock drivers. Its input faces the driver and loads
the clock wire to slow the edge. Its output has no sinks. These cells
add 120.1152 µm², bringing the folded tile to 1,548 custom cells and
352 HD cells. The launch rows reserve two sites between neighboring
data chains and at each outer edge for well taps. The longest run
without an empty site spans 49 sites (22.54 µm). The placement leaves
the sites open for tap insertion during layout assembly.

## Check the placement and use the extracted loads

The [tight dot audit](dot4_reg.json) records the following wire capacitances
under `interface.nets`. Each value includes coupling and excludes the
cell pin capacitance.

| Connection | Range (fF) |
| --- | ---: |
| Latch clock, `lc0`–`lc3` | 1.382–1.450 |
| Latch output to inverter, `lat0`–`lat31` | 0.130–0.203 |
| Inverter to driver, `mid0`–`mid31` | 0.060–0.105 |
| Driver to transmitter, `d0`–`d31` | 6.468–21.117 |
| Receiver to flop, `q0`–`q9` | 0.488–10.023 |

The earlier powered interface assumed 6 fF per latch clock and 2 fF
between successive data stages. Use the new SPEF to evaluate launch
and capture margins. A placement check cannot establish timing.

The [route audit](audit.py) regenerates the placement Tcl and checks both
`placed.def` and `routed.def` against the expected die, rows, instance
masters, coordinates, orientations and port boxes. To exercise the
assignment and geometry checks without OpenROAD or a PDK, run the
following from `wave-physical`.

```sh
python3 -B -m unittest discover -s surfing/registered_route -p test_place.py
```

The tests include intentionally changed rows, cells and ports. They fail
if the checker accepts any of those changes.
