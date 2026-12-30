# Fold the evaluation network into a second NMOS row

Use [folded.lef](folded.lef) with [folded.spice](folded.spice) for the five
arithmetic gates. The [generator](fold.py) starts from the same SPICE
source as [tight](../autocell/tight.json). It preserves every transistor,
device width, body connection and port. Pin locations, routing obstacles
and parasitics change. Regenerate the placement and routing when switching
libraries.

The [cut2_tx2 inventory](../compact_route/cut2_tx2.json) has 968 arithmetic
and relay instances. At 0.46 × 5.44 µm per site, the [folded widths](folded.json)
occupy **31,229.95 µm²**, down 19.30% from tight at 38,697.11 µm² and
18.11% from [inset](../dense/inset.json) at 38,136.58 µm².

| Cell | Count | Tight sites | Inset sites | Folded sites | NMOS moved up | Area saved vs tight (µm²) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `sbuf` | 232 | 10 | 11 | 9 | 0 | 580.56 |
| `sand` | 280 | 13 | 13 | 12 | 0 | 700.67 |
| `sxor` | 24 | 18 | 17 | 14 | 2 | 240.23 |
| `smaj` | 216 | 22 | 21 | 16 | 4 | 3,243.11 |
| `sxor3` | 216 | 20 | 19 | 15 | 3 | 2,702.59 |

The 2,984 sites saved include the cell rails and both taps. This comparison
excludes timing cells, I/O, capacitor sites and space between cells. It
measures cell footprints only. For example, the extracted wiring incident
on `smaj.fast` rises from 1.641 to 2.561 fF. See the
[electrical comparison](../folded_rc/README.md) for the load assumptions
and pulse checks.

## How placement changes

![Generated majority gate with four NMOS devices beside the PMOS row](smaj.svg)

The [placer](../autocell/place.py) samples 64 traversals of each polarity's
diffusion graph. For each NMOS order the generator tries moving the last
zero to six 1.50 µm evaluation devices alongside the shorter PMOS row.
A crossing between levels needs contacts and metal even when two
transistors could share diffusion in a flat layout. The router connects
upper-row ground nodes back to the bottom rail.

Gates with equal widths stay 480 nm apart on shared diffusion. At a width
change, the contact moves toward the narrower gate. The wider gate keeps
250 nm of diffusion beyond its poly edge. This reduces the pitch at the
step from 690 to 540 nm. Above shorter transistors, a second landing row
can reach metal 1 when adjacent contacts block the usual path.

The generator sorts the row pairs by site count and estimated horizontal
net span. It shifts the two levels independently in 20 nm steps and tries
up to 36 distinct metal routing problems. The [router](../autocell/route.py)
chooses metal paths and pin positions together. `placement_rank` is zero
for the first routable placement. The search does not establish minimum
possible widths.

Keep the well step in `sxor`, `smaj` and `sxor3` during assembly. A flat
well across those cells would cover the upper NMOS strip. Its diffusion
ends at least 345 nm from the right boundary so a neighbouring well can
reach the edge. The [well checks](../assembly/folded_pairs.json) cover
5,184 combinations of master pairs, reflections and gaps of zero to three
sites. See the [assembly guide](../assembly/README.md) for the treatment
of spaces between cells and shared supply contacts.

## Rebuild and verify

From `wave-physical`, run the offline tests with Python 3.10 or later.

```sh
python3 -B -m unittest discover -s surfing/cell_shrink
```

The tests regenerate the cells and LEF, check metal connectivity and mask
hashes, match the saved extracted devices individually against the
schematic, and recompute the area saving.

For physical verification, follow the [Magic and KLayout setup](../layout/README.md#rebuild-and-check)
and run the commands below. Use `--out DIR` to write under `DIR/folded/`.

```sh
python3 -B surfing/cell_shrink/fold.py
for file in folded.json folded.lef folded.spice smaj.svg; do
  cmp "surfing/cell_shrink/$file" "build/surfing/cell_shrink/folded/$file"
done
```

Magic runs full DRC before and after GDS readback. The two extracted decks
must match, and the MOS graph must match the source with external nodes
fixed. The separate access fixture lands all signal vias on metal 3 at
once and widens the supply strips. Its capacitance stays out of the SPICE
view. KLayout checks 20 touching instances after [joining like implants](../layout/abut.py)
across empty field. The five cells and their access fixtures have zero
Magic errors and the array has zero KLayout markers. The cell checks omit
distributed resistance, full-block power and signal wiring, antenna rules
and density.
