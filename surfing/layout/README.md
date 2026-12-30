# SKY130A layouts for the pulse datapath

Use the [extracted cells](rails.spice) in place of the
[dual-rail schematics](../cells/dual.spice) to include shared diffusion
geometry and internal capacitance in ngspice. The
[LEF abstracts](cells.lef) give the router the same metal shapes, pin
positions and cell dimensions. The [measurements](results.json) cover
each primitive in isolation and a test array of mirrored neighbours.

## Dimensions and connections

Each cell occupies a 5.44 µm row on a 0.46 µm site grid. Ground runs
along the bottom edge and VDD along the top, both in metal 1. Adjacent
rows in the test array mirror vertically and align column for column
to share the 0.34 µm supply strips. If the columns differ, independently
placed rail contacts can violate spacing. The [adder macro](../macro/route.py)
uses one contact grid across the shared rails. Every dynamic rail has its own well and substrate contacts. The signal pins have
0.28 × 0.38 µm metal 2 landing pads on the vertical routing grid.
The abstracts expose all contiguous pin metal, block the remaining
metal 1 and metal 2 shapes and reserve the local interconnect layer.

| Cell | Width (µm) | Area (µm²) | Drawn FETs |
| --- | ---: | ---: | ---: |
| Single-rail AND, `surf` | 7.36 | 40.04 | 13 |
| `sbuf` | 14.72 | 80.08 | 26 |
| `sand`, `sxor` | 16.56 | 90.09 | 30 |
| `smaj` | 18.40 | 100.10 | 34 |
| [Shared footer](../cells/balanced/majority.spice), `smaj_footer` | 19.32 | 105.10 | 36 |
| [Parity matrix](../fused/parity.spice), `sxor3` | 17.48 | 95.09 | 32 |
| [Parity with cross-coupled keepers](../fused/keeper.spice), `sxor3_keep` | 17.48 | 95.09 | 34 |
| [Transmitter](../io/io.spice), `surf_tx` | 8.28 | 45.04 | 18 |
| [Shared transmitters](../io/fanout.spice), `surf_tx2` / `surf_tx4` | 11.50 / 14.72 | 62.56 / 80.08 | 26 / 26 |
| Receiver, `surf_rx` | 9.20 | 50.05 | 18 |
| [Pulse shaper](../pulses/chain.spice), `surf_tap` | 4.14 | 22.52 | 8 |
| Inverter, NMOS width 0.70, 0.80 or 0.95 µm | 1.84 | 10.01 | 2 |
| Tree inverter, NMOS width 2.30 or 2.40 µm | 2.30 | 12.51 | 4 |

The [0.50 and 0.55 µm inverters](weak.spice), [1.15 µm inverter](taper.spice)
and [1.30 µm inverter](drive.spice) each take [10.0096 µm²](taper.json).
The [two smaller devices](weak.json) match the `inv` pins, rails and
obstructions in the [routed tile](../wires/full_raised.json). Use
`inv_050` or `inv_055` directly in the SPICE deck for these slots.
The [widest device](drive.json)
uses a lower well boundary to accommodate its 2.60 µm PMOS while
retaining the original `inv` metal and pin positions.
The [static pulse relay](relay.spice) takes [45.0432 µm²](relay.json),
43.75% less than `sbuf`. Each rail splits the 2.58 µm data NMOS into
two parallel fingers, giving 14 drawn FETs for the 12 devices in the
[schematic](../pseudo/relay.spice). These variants have individual
DRC and extraction checks outside the mirrored array.

The [first skewed receiver](sense.spice) and
[second skewed receiver](sense2.spice) use the receiver's footprint and
pin positions. Only the two rail input inverters change. Their NMOS and
PMOS widths are 0.95 and 0.70 µm in `surf_rx_sense`, and 1.20 and 0.45 µm
in `surf_rx_sense2`.

The output drivers of the pulse shaper, tree inverter, `surf_tx` and
`surf_tx2` use two parallel fingers per transistor. The SPICE views
retain the fingers and their individual junction areas and perimeters.
The [support LEF](support.lef) uses `inv` for the three narrow inverter
sizes and `tree_inv` for both wide sizes. Changing the width within
either group leaves the external metal unchanged. The
[alternative LEF](alternate.lef) supplies the shared transmitters and
three-input XOR. The [keeper variant](keeper.lef) fits the same
footprint as the original three-input XOR.

[Parallel drivers](boost.lef) occupy two or three adjacent copies of a
pulse shaper or tree inverter. Each input and output has a metal 2 strap.
The [corresponding SPICE file](boost.spice) retains all fingers, the
internal nodes of each copy and the capacitance of the straps. For
example, `inv_230_2x` models two 2.30 µm NMOS drivers on one output.
Use one such instance in place of the two individual calls.

For the [alternative pin layout](tracks.lef), use
[tracks.spice](tracks.spice) instead of `rails.spice`. It extends the
input pins of `sxor` and `smaj` to metal 3 track centres and moves the
`sxor` BT strap. The [alternative generator](tracks.py) keeps both
footprints fixed. The individual checks cover these two drawings. The
mirrored test array uses the original pins.

### Clear the fixed power grid

Use [raised.lef](raised.lef) with [raised.spice](raised.spice) for the
[power-grid routing experiment](../wires/clearance.py). The lowest
metal 2 rectangle starts 350 nm above the row boundary. A 185 nm
supply landing plus 140 nm of spacing requires 325 nm. The new data
pad centres are at 540, 1220, 1900 or 2580 nm. The timing bus moves
to 2760 nm.

The [access fixture](raised.py) places a via on every signal at once.
It includes 480 nm metal 1 and 370 nm metal 2 supply strips, 200 nm
via cuts and 740 × 330 nm metal 3 landings. The landings meet the
minimum metal area for the isolated check. Fixed metal 3 power stripes
are outside this fixture. A low signal under such a stripe can require
an escape on metal 2 before going up. The [cell measurements](raised.json)
exclude the fixture from the extracted capacitances.

## Connect the extracted views

Keep `.option scale=1u` and the SKY130 model setup from the
[gate sweep](../README.md#reproduce). Supply `vdd` explicitly and use
node `0` for substrate and ground. The exported port order follows the
source schematics. Each file contains fixed dimensions, so omit the
schematic sizing parameters on instantiation.

* [rails.spice](rails.spice) defines `sbuf`, `sand`, `sxor` and `smaj`.
  [majority.spice](majority.spice) adds `smaj_footer`, whose bottom
  devices share a 1.10 µm footer on each rail.
* [support.spice](support.spice) defines `surf_tx`, `surf_rx`,
  `surf_tap_240` and the five inverter sizes. The suffix is the NMOS
  width in hundredths of a micrometre. Use [deck.remap](deck.py) on the
  generated deck to replace the explicit inverter and pulse shaper calls.
  Replace the schematic includes separately.
* [fanout.spice](fanout.spice) provides `surf_tx2` and `surf_tx4` at
  their default widths. [parity.spice](parity.spice) adds `sxor3`.
  [keeper.spice](keeper.spice) defines the same `sxor3` ports with
  cross-coupled keepers. Include exactly one of these XOR variants.
  [single.spice](single.spice) defines the original `surf` with the
  0.80 µm assist. Including both this file and `and.spice` would
  duplicate `surf`.
* For the [shared model cards](../tile/shared.py), apply
  `deck.shared(text)` to each extracted file before staging. This
  replaces the SKY130 primitive wrappers with MOS instances using the
  same layout parameters.

`incident_wire_ff` adds up capacitors attached to each node, including
coupling to other signals. This is a wiring diagnostic. The extracted
SPICE files already include these capacitors. Intrinsic device
capacitance comes from the BSIM models. Add the external network once.
The files omit distributed internal wire resistance and coupling between
cells. A placement or route using the LEFs alone cannot establish timing
or pulse integrity.

## How much does resistance change one XOR?

[Magic’s resistance extraction](resistance.py) adds 86 resistors on
the 19 signal nets of [one XOR](resistance.spice), keeping both supplies
ideal. The test contracts those resistors to shorts and checks the
resulting MOS graph against `sxor`. This control preserves the exact
capacitors of the distributed model. The ordinary `rails.spice`
extraction has slightly different ground capacitances.

The [TT measurements](resistance.json) use 1.8 V, 25 °C, 6 fF per
output, 80 ps edges and a 2 ps maximum step. Each input repeats
three times at 1500 ps spacing. The first pulse conditions the gate.
The second leaves `fast` low. The third raises `fast` 30 ps after
data. Data and `fast` pulses last 180 and 244 ps at half supply.
The table gives half-supply input-to-output delays in ps.

| Inputs | Assistance | Standard extraction | Same RC deck with shorts | Distributed RC |
| --- | --- | ---: | ---: | ---: |
| 01 | Off | 97.80 | 97.89 | 102.66 |
| 01 | On | 79.27 | 79.33 | 82.54 |
| 11 | Off | 97.58 | 97.67 | 103.94 |
| 11 | On | 79.15 | 79.20 | 83.03 |

For these inputs the resistors add 3.21–3.83 ps with assistance
and 4.77–6.27 ps without it. The largest inactive output peak was
0.221 V. The raw resistance deck exposes the substrate as its first
pin. Use `Xcell 0 vdd af bt bf at fast yt yf sxor` for this file.
Coupling remains lumped between nets. This experiment gives no
bound on other pulse shapes, corners or cells.

## Rebuild and check

From `wave-physical`, run the saved checks with Python 3.10+.

```sh
python3 -B -m unittest discover -s surfing/layout
```

The checks regenerate the LEFs, compare transistor connectivity and
geometry with the source netlists, recompute the wiring totals and
verify hashes for the layout inputs and saved views.

To regenerate the measurements, use Linux with Bash, curl, GNU coreutils,
tar, Make, a C compiler, Tcl development files, Python 3.10+ and KLayout
0.29.8. The [setup script](setup.sh) downloads pinned Magic 8.3.722,
[Open PDKs process files](https://github.com/RTimothyEdwards/open_pdks/tree/196b1cb35212a08ab2c52bf293dd96154a9e8b7d/sky130/magic)
and the [OpenRAM DRC deck](https://github.com/VLSIDA/OpenRAM/blob/d555e67fb1c7837b6714127dc089769f729508fc/technology/sky130/tech/sky130.lydrc).
It checks the source hashes and builds locally under
`build/surfing/layout`. If Tcl discovery fails, pass
`--with-tcl=/path/to/directory` for the directory containing
`tclConfig.sh`.

```sh
bash surfing/layout/setup.sh
python3 -B surfing/layout/build.py
cmp surfing/layout/results.json build/surfing/layout/results.json
```

The main build generates 26 different cells plus two alternative
pin layouts under `build/surfing/layout/tracks/`. To reproduce the
standalone tuning and resistance experiments after setup, use the
commands below. The resistance experiment needs ngspice 45.2 and the
[transistor models](../README.md#reproduce).

```sh
python3 -B surfing/layout/raised.py
python3 -B surfing/layout/weak.py
python3 -B surfing/layout/taper.py
python3 -B surfing/layout/drive.py
python3 -B surfing/layout/relay.py
python3 -B surfing/layout/resistance.py
cmp surfing/layout/resistance.json build/surfing/layout/resistance/resistance.json
```

Inspect `build/surfing/layout/<name>.gds` in KLayout and the corresponding
`.log`, `.ext` and `.spice` files for Magic's diagnostics and extraction.
The [builder](build.py) runs Magic's full DRC on the drawing and again
after reading the GDS into a fresh process. It requires identical
extracted decks. The [comparison](compare.py) fixes the pin names,
matches internal nets bijectively and compares the MOS type, length,
width, gate and bulk. It allows source/drain exchange and sums parallel
widths for the connectivity check.

The [abutment test](abut.py) puts each cell next to a mirror and repeats
the row upside down. When left edges face each other, matching tap
implant masks are 0.13–0.15 µm apart. The array generator joins
like implants across gaps up to 0.38 µm after flattening. It rejects
a bridge across active silicon or an opposite implant. Any other
assembly needs its own mask merge and DRC. Open `abut.gds` with
`abut.lyrdb` to inspect KLayout markers. These checks cover the generated cells and those
specific boundaries. They exclude full-chip density, antenna, supply
integrity and foundry signoff.
