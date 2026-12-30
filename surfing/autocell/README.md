# Generate a SKY130A cell from SPICE

The [compiler](generate.py) takes a transistor netlist and chooses the
device order, diffusion sharing, contact positions, wires, vias and
signal pins. It produces a 5.44 µm standard cell for the double-height
rows in the [physical routing flow](../compact_route/README.md).

From `wave-physical`, follow the [Magic and KLayout setup](../layout/README.md#rebuild-and-check)
once. Then compile the [six-transistor example](aoi21.spice).

```sh
python3 -B surfing/autocell/generate.py --top aoi21 --param wn=0.90 \
  --output y --pitch 480 --paired surfing/autocell/aoi21.spice
```

This produces a 2.76 × 5.44 µm gate under
`build/surfing/autocell/custom_aoi21/`. Inspect `aoi21.svg` for an overview,
`aoi21.gds` for the masks and `aoi21.rows.json` for gate order and shared
diffusions. Use `custom_aoi21.lef` for routing and `custom_aoi21.spice` for
simulation. A successful run prints the path to `custom_aoi21.json`,
which records dimensions, extraction results and checks.

To compile a hierarchical circuit, pass the files defining its components
together. This example overrides the pulse shaper's output inverter width.

```sh
python3 -B surfing/autocell/generate.py --top surf_tap --param wn=2.4 \
  --output y --pitch 480 surfing/and.spice surfing/pulses/chain.spice
```

The shaper occupies nine sites and has nine physical transistors after
folding. Add `--out DIR` to place the output under `DIR/custom_surf_tap/`.
Use separate output roots to retain several versions of the same top.

## Input and diagnostics

* Supply `.subckt` definitions with `X` instances, `+` continuations and
  full-line `*` comments. The leaf models are `sky130_fd_pr__nfet_01v8`
  and `sky130_fd_pr__pfet_01v8` in drain, gate, source, bulk order.
  Use `vdd` as a top-level port. Ground can be node `0` or a `vss` port.
  Connect NMOS bodies to ground and PMOS bodies to `vdd`.
* Use dimensions in micrometres as in `.option scale=1u`. The channel
  length is 0.15 µm. Widths start at 0.42 µm and follow a 5 nm grid.
  Parameter values can be numbers, references or products such as
  `{2*wn}`. Repeat `--param` to set multiple top-level parameters.
  The extractor recomputes source and drain areas and perimeters.
* Names use letters, digits and underscores. The compiler folds case.
  Top names start with a letter. `source` and `abut` are reserved for
  build files. Pass the subcircuit files directly, leaving simulator
  controls, includes, passives and model definitions in the testbench.
* By default, signal ports on diffusion are outputs and gate-only ports
  are inputs. To override this for pass networks, specify each output
  with `--output`. The other signals become inputs.
* An unsupported netlist or failed route exits with an error. For example,
  `--param wn=0.381` in the first command identifies the undersized
  `xna`. A route failure reports the last conflict after the placement
  search. Retry a crowded cell with a larger `--pitch`. Legal minimum
  gate pitches are 480, 510, 690 (default) and 920 nm. Inspect
  `<top>.log`, `readback/`, `access/` and `abut.lyrdb` for physical
  check failures. Use the final library views only after verification.

## How the routing is chosen

![Generated three-input XOR with keeper devices and signal routing](sxor3.svg)

The [placer](place.py) flattens the hierarchy and splits wide devices
into equal or nearly equal fingers on the width grid. For each polarity,
the source and drain nets are graph vertices and each transistor is an
edge. Euler trails give continuous diffusion strips. The placer samples
64 traversals per row and ranks the row pairs by width, net span and
aligned gates. `--paired` first tries columns sharing a gate with a
PMOS twice the NMOS width. This allows up to 2.40 µm per PMOS finger
with a lower well edge. Other networks use independent rows with
limits of 1.50 µm NMOS and 2.00 µm PMOS. The two-tap template spans up to
29.44 µm.

The [geometry builder](draw.py) omits contacts on unbranched series
junctions. Where pitches differ from the 460 nm routing grid, it tries
horizontal offsets of the rows and bridges the remaining distance in
local interconnect. The [router](route.py) reserves the contacts, then
joins each terminal to the existing net tree by least-cost paths over
metal 1 and metal 2. It penalizes shared points on successive passes
and can reorder nets by horizontal span. It draws a solution only when
different nets occupy disjoint routing points. The search is bounded
to eight ranked placements per mode and 64 routing passes per placement.

Each signal gets a 0.28 × 0.38 µm metal 2 pad on a vertical track at
a metal 3 crossing. Metal 1 carries ground at the bottom and VDD at
the top. The [abstract](views.py) exposes the contiguous metal touching
each pin and blocks other metal and local interconnect.

## Measured libraries

Each site is 0.46 × 5.44 µm, or 2.5024 µm². These widths include both
rails and body contacts. The first two rows use the same
[timing-reset schematics](../lean/family.py) as the manual layout.

| Gate pitch | Buffer | AND | XOR | Majority | Three-input XOR |
| --- | ---: | ---: | ---: | ---: | ---: |
| [690 nm](auto.json) | 12 | 15 | 21 | 27 | 24 |
| [480 nm](tight.json) | 10 | 13 | 18 | 22 | 20 |
| [Manual inset](../dense/inset.json) | 11 | 13 | 17 | 21 | 19 |

Use [tight.lef](tight.lef) with [tight.spice](tight.spice) for the
480 nm arithmetic and [narrow.lef](narrow.lef) with
[narrow.spice](narrow.spice) for control and I/O. The
[narrow results](narrow.json) include four-site inverters through
1.15 µm, five-site tree drivers, a nine-site shaper, 15/18/24-site
transmitters for one/two/four output pairs and a 16-site receiver.
The 690 nm set comprises [auto](auto.json), [control](control.json)
and [weak](weak.json). Match the named LEF and SPICE views to the
same placement. The layouts can differ in width, pin location and
parasitic load.

The [variant](variant.json) changes the circuit at 690 nm. Restoring
the series evaluation stacks and widening the reset PMOS to 1.40 µm
raises the buffer from 10 to 12 transistors and the AND from 12 to
16. Both use the same placement and routing algorithms.

## Rebuild and check

The offline tests need Python 3.10+ and the repository sources. They
recompute placement, routing, geometry hashes and LEF, compare the
extracted devices and capacitance totals, and check for opens and shorts
on the routed metal.

```sh
python3 -B -m unittest discover -s surfing/autocell
```

To rerun physical verification, regenerate a library and compare the
outputs. Replace `tight` with any of the other five library names.
The optional `--out DIR` writes to `DIR/<library>/`.

```sh
python3 -B surfing/autocell/generate.py --example tight
for ext in lef spice json; do
  cmp "surfing/autocell/tight.$ext" "build/surfing/autocell/tight/tight.$ext"
done
cmp surfing/autocell/sxor3.svg build/surfing/autocell/tight/sxor3.svg
```

Magic runs full DRC on the initial drawing and after GDS readback.
The two extractions must agree. The MOS comparison fixes external
ports, matches internal nodes bijectively, permits source/drain reversal
and sums parallel finger widths. The extracted library retains individual
fingers, junction geometry and capacitances in fF. It omits distributed
wire resistance. The separate access fixture adds all signal vias and
metal 3 landings together, plus widened metal 1 and metal 2 supply strips.
Its capacitance stays out of the extracted library.

KLayout checks four touching orientations of each cell after the
[fixture](../layout/abut.py) joins like implant masks across empty
field up to 0.38 µm. The 480 nm arithmetic and control arrays contain
20 and 52 instances respectively and produced zero markers. These
arrays align rail contacts between rows. Different neighbours, power
via stacks and full routing need their own checks. The cell tests
exclude chip-level density, antenna rules, electrical timing and
foundry signoff.
