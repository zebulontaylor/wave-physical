# Smaller SKY130A pulse cells

Use [inset.lef](inset.lef) and [inset.spice](inset.spice) together for
the smallest drawings. They retain the original 5.44 µm row height,
0.46 µm site pitch and dual-rail port order. The [tile inventory](../area/COMPACT.md)
counts each occurrence and includes its timing and interface costs. The
[route](../compact_route/README.md) and [connected transistor tests](../lean/connected.py)
check different constraints. An area saving alone cannot establish a usable period.

![Feedback and timing-reset buffer diffusions drawn to the same scale](sbuf.svg)

## What sets the width

The [feedback layout](../layout/cells.py) reserves 14 sites per rail for
the body contacts and output stage, plus two sites per evaluation stack.
A buffer with one stack on each rail occupies 32 sites. An AND with
one true and three false stacks occupies 36 sites. Each site costs
2.5024 µm². Making only the input transistors narrower leaves the
28 fixed sites in both cells.

The [timing-reset rail](../lean/rail.spice) removes the three feedback
inverters and separate precharge transistor from each rail. The falling
edge of `fast` turns the pull-up back on. Recovery depends on the data
stack turning off in time. On both rails the assist transistor and output
inverter share one NMOS diffusion, and the pull-up and inverter share a
PMOS supply contact.

The table gives drawn sites per dual-rail cell, including body contacts.
The three-input XOR includes its two cross-coupled keepers throughout.

| Drawing | Buffer | AND | XOR | Majority | Three-input XOR |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Feedback](../layout/results.json) | 32 | 36 | 36 | 40 | 38 |
| [Primary](primary.json) | 16 | 20 | 20 | 24 | 22 |
| [Single](single.json) | 14 | 20 | 20 | 24 | 22 |
| [Short](short.json) | 14 | 16 | 20 | 24 | 22 |
| [Strong](strong.json) | 14 | 16 | 20 | 24 | 22 |
| [Joined](joined.json) | 12 | 14 | 18 | 22 | 20 |
| [Inset](inset.json) | 11 | 13 | 17 | 21 | 19 |

* `primary` keeps the evaluation stacks and uses 1.40 µm reset PMOS
  devices. `single` replaces each buffer stack with one 1.00 µm NMOS
  and sets reset widths to 1.20 µm except for 0.80 µm on three-input XOR.
* `short` uses two parallel 1.00 µm devices on the false rail of AND.
  Either false input can fire that rail before its partner arrives.
* `strong` widens the three-input XOR reset devices to 1.20 µm, leaving
  the `short` pin shapes and obstructions unchanged. The separate 0.42 µm
  cross-coupled devices retain their width.
* [Joined and inset](joined.py) use the same transistor netlist as
  `strong`. The evaluation network starts at the inverter's grounded
  source, removing one diffusion gap on each rail. `inset` recovers a
  third site by moving the substrate contact over a short NMOS and the
  well contact above the evaluation network. It retains both contacts.

The last three drawings have different internal loads. For example, the
capacitors incident on the majority's `fast` pin total 1.866, 1.944 and
1.949 fF respectively. The SPICE files include these capacitances and
the extracted diffusion areas and perimeters. Intrinsic transistor
capacitances come from the SKY130 models. Add only the external wiring
and loads. The decks omit distributed resistance inside the cells.

## Rebuild or check the views

From `wave-physical`, run the offline checks with Python 3.10+.

```sh
python3 -B -m unittest discover -s surfing/dense
```

To generate layout files, follow the [Magic and KLayout setup](../layout/README.md#rebuild-and-check)
first. Regenerate one profile or omit its name to regenerate all six.

```sh
python3 -B surfing/dense/generate.py inset
cmp surfing/dense/inset.json build/surfing/dense/inset/inset.json
python3 -B surfing/dense/drawing.py
cmp surfing/dense/sbuf.svg build/surfing/dense/sbuf.svg
```

The [generator](generate.py) leaves the GDS, Tcl, extraction and logs
under `build/surfing/dense/<profile>/`. It runs Magic full DRC before and
after GDS readback, requires identical extractions and compares each MOS
graph with the [selected schematic](../lean/family.py). A separate access
fixture puts a via and metal 3 landing on every signal simultaneously,
with 480 nm metal 1 and 370 nm metal 2 supply strips. Its capacitance is
excluded from the cell deck.

The [mirrored array](../layout/abut.py) places four copies of each gate
in two rows. It closes gaps up to 380 nm between like implants across
empty field before running KLayout DRC. Other placements need their own
implant and shared rail contact checks. These tests exclude fixed metal 3
power stripes, full-chip density, antenna rules and supply integrity.
