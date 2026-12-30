# Restore transmitter swing and input overlap

On the [fixed-spine route](../wires/spines.json), the wire on `n48`
contributes 48.904 fF before two buffer inputs. The original transmitter
drives this rail to only 1.348 V in the four-AND test. The [stronger
transmitter](tx.spice) reaches 1.732 V. Gate 640 then passes in the
small test. It still falls short of 1.62 V when all 256 AND gates
switch in the larger test.

## Select and draw the transmitters

[Choose the larger load](tx.py) of each transmitter's two rails using
the [same sink estimate](README.md#choose-the-output-devices) as the
data gates. Above 30 fF, duplicate the final 1.6 µm NMOS and 3.2 µm PMOS
inverter on each rail. Both copies share the same input and output. The
launch signal still drives two NAND gates.

```text
d ──────────┬─ NAND(d, launch) ─── tb ──┬─ inv ─┬── one
            │                          └─ inv ─┘
            └─ inv ─ db
                     └─ NAND(db, launch) ─ fb ─┬─ inv ─┬── zero
                                               └─ inv ─┘
```

The [plan](tx_plan.json) changes transmitters 48, 49, 50, 52, 53, 56,
57, 58 and 59. The [layout](tx_layout.json) grows from 18 to 25 sites,
adding 17.5168 µm² per instance and 157.6512 µm² for all nine. When a
route already uses the [wider abstract](tx.lef), the simulator keeps
the exact `tx_drive` list in its physical graph. The new capacitances
can change which transmitters would cross the threshold.

For example, the [raised-pin route](../wires/full_raised.json) contains
seven stronger transmitters. Three of those are now below 30 fF, while
13 other transmitters exceed 30 fF. The heaviest new load is 52.083 fF
on transmitter 51. The optional `--augment-tx` experiment keeps all
seven placed cells and adds the [13 new substitutions](tx_augmented.json)
on the existing wires. Their additional 227.7184 µm² of drawn area
is outside the reported routed cell area.

## Compare the pulses

The [cone test](../extracted/cone.py) launches zero then all ones 1,200 ps
apart at TT, 1.8 V and 25 °C. It keeps the distributed signal resistance
and grounds each side of coupling capacitances. Each cut branch still
drives one load cell, whose other unconnected inputs are tied low.
All four tests use the same routed wires with the [timing and data
changes](../extracted/README.md#test-the-complete-tile). These are
substitutions on the original wiring. A new placement can change the
loads and pulse timing.

The matched tests cover ANDs 512, 513, 547 and 640. Their 90 active and
177 load cells are identical except for transmitter selection. Overlap
is the earlier input fall minus the later input rise at half supply,
measured at the two AND input pins. All peaks are in volts.

| Transmitters | n48 | n49 | n59 | n640 overlap (ps) | n640 | t640 | Failing driver pairs | Failing input pairs |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Original | 1.348 | 1.471 | 1.624 | 33.686 | 0.498 | 0.577 | 4/24 | 4/22 |
| Stronger | 1.732 | 1.781 | 1.819 | 61.421 | 1.731 | 1.845 | 0/24 | 0/22 |

A separate six-AND test adds gates 652 and 653 and uses extracted devices
and internal capacitance for the [resized logic](sized.spice) and
[stronger transmitters](tx_layout.spice). The other cells keep their
schematic models. All 32 driver and 31 receiving pairs pass. The weakest
driver, `n48`, reaches 1.693 V. The shortest overlap is 72.458 ps at
gate 652, whose false rail reaches 1.803 V. Both the test boundary and
the device models change, so the four- and six-AND measurements cannot
isolate the effect of internal capacitance.

## Check all 256 partial products

The larger test keeps 884 active and 284 load cells before adding
parallel timing drivers. It uses the same schematic models and nine
transmitter replacements as the stronger four-AND test. Both words
pass at all 64 transmitters, 384 buffers and 896 receiving pairs.
The weakest input pin reaches 1.650 V. All 512 AND pulses cross half
supply. Eight fall short of the 1.62 V peak requirement, split equally
between the two launches. The table lists the five affected gates.

| AND gate | False overlap (ps) | False peak (V) | True overlap (ps) | True peak (V) |
| --- | ---: | ---: | ---: | ---: |
| 640 | 61.540 | 1.481 | 64.670 | 1.777 |
| 644 | 56.320 | 1.277 | 54.166 | 1.364 |
| 648 | 74.805 | 1.683 | 64.736 | 1.539 |
| 652 | 47.332 | 1.123 | 49.872 | 1.455 |
| 653 | 53.165 | 1.412 | 50.428 | 1.396 |

At gate 640, the two cone sizes differ by 0.119 ps in input overlap
and 0.251 V in output peak. The cut changes which neighboring
devices switch. A single half-supply overlap measurement cannot predict
the resulting pulse height.

[Measurements](tx_results.json) cover both polarities at each driver
and receiving pin. The [checker](tx_results.py) requires one pulse on the
false rail followed by one on the true rail. Each pulse must reach 90%
of supply while the opposite rail stays below half supply. Both rails
must reset below 10% before each event and at the end.
Timing fields give ranges over both words. A positive
`last_input_minus_fast_ps` means the last input arrives after the local
assist rises. The tests stop at the AND outputs. Later arithmetic and
stored results require a [complete tile test](../extracted/README.md#test-the-complete-tile).

## Delay buffer reset

A separate [buffer variant](../cells/width/width.spice) keeps the
evaluation and output stages of the original single-strength buffer.
Its 0.42 µm PMOS in R3 charges the larger R4 gate, whose NMOS and PMOS
widths are 1.25 and 2.5 µm. This delays reset so an early input can
remain high until its partner arrives. The tests above use the original
reset circuit.

The [buffer layout](draw_wide.py) extends the well around R4. It keeps
the original 14.72 × 5.44 µm footprint and every metal shape in the LEF.
The [standard pins](wsbuf.lef) match the standard and track-based routes.
The [raised pins](wsbuf_raised.lef) match the raised route instead.
Use the matching extracted model, [standard](wsbuf.spice) or
[raised](wsbuf_raised.spice). Both have the subcircuit name `wsbuf`.
The [standard XOR](wsxor.spice) and [raised XOR](wsxor_raised.spice)
use the same reset devices. The `--wide` switch changes only
single-strength buffers in the routed tile. The `--wide-xor` experiment
also changes selected XORs paired with buffers.

Magic reports zero errors before and after GDS readback on both buffers,
the XOR and the stronger transmitter. The device check matches all four
MOS terminals to the schematic. KLayout checks mirrored groups of four
transmitters touching four [standard buffers](wsbuf_abut.json),
[raised buffers](wsbuf_raised_abut.json), [standard XORs](wsxor_abut.json)
or [raised XORs](wsxor_raised_abut.json) using the [implant bridging
rule](../layout/abut.py). All four arrays have zero markers.

## Reproduce

From `wave-physical`, use the [layout tools](../layout/README.md#rebuild-and-check)
and [ngspice setup](../README.md#reproduce). The drawing commands write
under `build/surfing/drive/transmitter`, `build/surfing/drive/wide` and
`build/surfing/drive/wide/raised`. The XOR drawings go under
`build/surfing/drive/wide/xor`.

```sh
python3 -B surfing/drive/draw_tx.py
python3 -B surfing/drive/draw_wide.py --abut
python3 -B surfing/drive/draw_wide.py --raised --abut
python3 -B surfing/drive/draw_wide.py --xor --abut
python3 -B surfing/drive/draw_wide.py --xor --raised --abut
python3 -B -m unittest discover -s surfing/drive
```

Prepare the [fixed-spine route](../wires/README.md). Each cone needs a
fresh directory under `build/surfing/extracted`. The last command checks
the deck and sample digests, verifies the matched pair and writes the
four measurements together. Use `--route` to check a rebuilt route
whose SPEF timestamp differs from the saved plan.

```sh
route=build/surfing/wires/spines
python3 -B -m surfing.drive.tx "$route"
python3 -B surfing/extracted/cone.py "$route" --name tx_control \
  --resize --boost --taper --period 1200 --stop 2750 --gates 512 513 547 640
python3 -B surfing/extracted/cone.py "$route" --name tx_double \
  --resize --resize-tx --boost --taper --period 1200 --stop 2750 --gates 512 513 547 640
python3 -B surfing/extracted/cone.py "$route" --name tx_extended \
  --resize-extracted --resize-tx --boost --taper --period 1200 --stop 2750 \
  --gates 512 513 547 640 652 653
python3 -B surfing/extracted/cone.py "$route" --name tx_prefix \
  --resize --resize-tx --boost --taper --period 1200 --stop 2750 --gates $(seq 448 703)
python3 -B -m surfing.drive.tx_results build/surfing/extracted --route "$route" --prefix \
  > build/surfing/extracted/tx_results.json
```

To check the post-route choices, prepare the [raised-pin route](../wires/README.md#route-the-drawn-cells-on-the-paired-placement)
and compare the two plans. Only the second lists additional transmitters
under `extra_tx`.

```sh
python3 -B -m surfing.drive.tx build/surfing/wires/full_raised
python3 -B -m surfing.drive.tx build/surfing/wires/full_raised --augment
```
