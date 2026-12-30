# Test connected pulses with routed wires

The [complete fixed-spine simulation](evidence/spines_sized_tt.json)
fails two of three stored-word checks. Changes to drive strength and
pulse width restore both launches in the [six-AND test](evidence/raised_repair.json).
The [revised full-tile trace](evidence/raised_partial.json) ends before
the first read, so it establishes no working tile throughput.

Two long buffer outputs in the [grouped tile](../wires/grouped.json)
fail the 90% peak check at TT. The extracted wire alone adds 62.10 fF
to `n74` and 61.19 fF to `n80`. Each also drives two buffer inputs.
Increasing the drive strength on the same wires restores the peaks on
the two paths shown below.

## Follow the pulses into two AND gates

The [cone test](cone.py) launches zero and then all ones 1 ns apart at
1.8 V and 25 °C. It keeps the input paths of AND gates 469 and 483,
including their transmitters and pulse trees. The 54 active cells drive
119 additional load cells. Each cut branch keeps its first load and ties
that load's other unconnected inputs low. This preserves input devices
but changes the switching of neighboring cells. The complete tile has
no such cuts.

Each row gives the first word's false-rail peaks in volts. Overlap is
the earlier input fall minus the later input rise at half supply on the
AND gates' actual input pins. The last column counts peaks below 1.62 V
on both polarities of all 14 data pairs across the two launches.

| Circuit | n74 | n80 | AND 469 overlap (ps) | n469 | AND 483 overlap (ps) | n483 | Weak peaks |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [Nominal wires](evidence/ideal.json) | 1.831 | 1.831 | 149.315 | 1.870 | 149.288 | 1.890 | 0/28 |
| [Grouped RC](evidence/rc.json) | 1.411 | 1.410 | 49.233 | 1.660 | 37.807 | 1.334 | 5/28 |
| [Grouped RC with stronger data gates](evidence/resized.json) | 1.841 | 1.840 | 113.444 | 1.837 | 160.630 | 1.827 | 0/28 |

On the routed wires, the false inputs of gate 483 are high from
817.119 to 982.222 ps and 686.367 to 854.926 ps. The late pulse comes
through buffer 225 from buffer 80. The resulting weak output still crosses
half supply. Counting only logic transitions misses this failure.

The [drive selection](../drive/resize.py) chooses one size per gate using
the heavier of the two rails. Buffers 74 and 80 get the [strong buffer](../drive/strong.spice)
at strength 4. It uses a single pull-down and four parallel output
inverters. The experiment reuses the original wiring. Placing and routing
the larger cells could change both the load and the measured overlap.

## Restore the overlap at the partial products

In the [first launch of the complete tile](evidence/first_products.json),
transmitters 48, 49 and 59 produce weak false pulses. The first two
buffer levels recover full peaks. The late arrivals still leave eight
of 256 AND outputs below 1.62 V, including six that never cross 0.9 V.
Gate 652 gets two good inputs from 633.488 to 787.802 ps and 769.385
to 936.882 ps. They overlap for just 18.417 ps. Its output reaches
0.304 V.

The next test cuts out the paths to three of the affected AND gates and
a later XOR. Both runs use the same 116 active cells and 202 load cells
on the fixed-spine route. They include the same [stronger transmitters](../drive/tx.py)
and data gates, the same boosted timing network, and launches 1.2 ns
apart. The second run uses [a slower reset](../cells/width/width.spice)
in single-strength buffers. It reduces the third inverter's PMOS width
from 1.1 to 0.42 µm and raises the fourth inverter's NMOS width from
0.55 to 1.25 µm with a 2.5 µm PMOS. The preceding output still drives
the same input devices.

The table gives the change from [original reset](evidence/tx_focus.json)
to [slower reset](evidence/tx_wide.json) on those paths. Both launches
matter. For instance, the original gate 648 clears 1.62 V only on the
first word.

| Gate | First overlap (ps) | First peak (V) | Second overlap (ps) | Second peak (V) |
| --- | ---: | ---: | ---: | ---: |
| AND 648 | 73 → 131 | 1.642 → 1.828 | 62 → 118 | 1.395 → 1.834 |
| AND 652 | 45 → 92 | 0.864 → 1.844 | 47 → 97 | 1.275 → 1.838 |
| AND 653 | 51 → 98 | 1.243 → 1.834 | 48 → 98 | 1.119 → 1.808 |
| XOR 1086 | 53 → 107 | 1.713 → 1.910 | 55 → 110 | 1.816 → 1.911 |

With slower reset, all 38 active driver pairs and 37 input pairs in this
cut meet the expected data, peak and return-to-zero checks. Use the
`checks` field in the report for this comparison. Some internal rails
remain quiet on both launches. For example XOR 872 sends zero twice,
so its true rail should stay low.

## Reproduce

From `wave-physical`, prepare the `grouped` and `spines` builds as described
in the [routing guide](../wires/README.md). Use the [ngspice setup](../README.md#reproduce).
The saved runs used ngspice 45.2 with KLU and a maximum step of 5 ps.

```sh
python3 -B -m unittest discover -s surfing/extracted
python3 -B surfing/extracted/cone.py build/surfing/wires/grouped --name cone_ideal --ideal
python3 -B surfing/extracted/cone.py build/surfing/wires/grouped --name cone_rc
python3 -B surfing/extracted/cone.py build/surfing/wires/grouped --name cone_resized --resize
python3 -B surfing/extracted/cone.py build/surfing/wires/spines \
  --name cone_spines --resize --boost --taper --gates 465 593
python3 -B surfing/extracted/cone.py build/surfing/wires/spines \
  --name cone_spines_layout --resize-extracted --boost --taper --gates 465 593
python3 -B surfing/extracted/cone.py build/surfing/wires/spines \
  --name tx_focus --resize --resize-tx --boost --taper --period 1200 \
  --stop 2750 --gates 648 652 653 1086
python3 -B surfing/extracted/cone.py build/surfing/wires/spines \
  --name tx_wide --resize --resize-tx --boost --taper --wide --period 1200 \
  --stop 2750 --gates 648 652 653 1086
```

Each command uses a fresh directory under `build/surfing/extracted/`.
Inspect `run.sp`, `run.log`, `trace.raw`, `edges.json` and `results.json`.
Use `--measure-only` with the original options to reread the trace.
Rebuilding the route changes the timestamp in the SPEF hash.
The sample hash omits the ngspice date.

## Test the complete tile

```sh
python3 -B surfing/extracted/run.py build/surfing/wires/spines \
  --name spines_sized_tt --resize --boost --taper --period 1200
```

This [complete tile test](evidence/spines_sized_tt.json) exits with code 1.
The fixed-spine proxy receives three consecutive launches. All 2,000
timing pins and 68 taps pass. Across the three words, 161 of 2,000 data
driver pairs and 194 of 3,104 data input pairs have a missing or weak
pulse. Fifteen of 40 receiver pairs fail. The receivers start cleared,
so the correct zero read can hide missing pulses.

| Input word | Read (ps) | Expected | Stored | Wrong bits |
| --- | ---: | --- | --- | ---: |
| `0x0000000000000000` | 2600 | `0x0000000000` | `0x0000000000` | 0 |
| `0xffffffffffffffff` | 3800 | `0xe1384e1384` | `0x80284e1284` | 5 |
| `0x0f010c09d8b3e8f3` | 5000 | `0x1ec7b1ec7b` | `0x0007b5ecfb` | 8 |

The first wrong stored bit is bit 8 at the second read. Gate 1960 gets
two strong inputs. Its false A input falls at 3135.574 ps, just 35.690 ps
after its true B input rises. The local assist rises at 3232.917 ps.
The required true output peaks at 0.257 V. This later failure points to
another opportunity to delay reset, this time on the XOR that supplies A.

`--resize` changes 232 data gates. `--boost` adds 45 [parallel timing drivers](../tree/routed.py).
`--taper` reduces the first two inverter pairs of each spine from 0.95
to 0.8 µm NMOS width to lengthen the transmitter pulse. The other spine
pairs stay at 0.95 µm. These edits change devices on fixed wires, with
no added routing or power impedance.

The fixed-spine cone tests the same device edits on two other paths
through buffers 72 and 104 at a 1 ns launch interval. It keeps 71 active
and 138 load cells before adding 13 parallel drivers. In both runs all
26 data rails peak above 1.62 V. The weakest is `n272`. Each overlap
column gives the false and true input overlaps in ps.

| Stronger data cells | Minimum peak (V) | AND 465 | AND 593 |
| --- | ---: | ---: | ---: |
| [Schematic](evidence/spines.json) | 1.771 | 163.371 / 161.678 | 125.355 / 115.492 |
| [Layout-derived](evidence/spines_layout.json) | 1.787 | 186.544 / 196.748 | 174.325 / 177.366 |

The [checker](check.py) tests the data pairs at both driver and receiver,
the transmitted bits, the timing pulses, and the stored 40-bit result.
It requires a return below 10% of supply between data pulses, peaks of
at least 90%, and data edges within half a period of the corresponding
assist. A read two periods after the launch uses the two simulated samples
bracketing that instant. Both must be below 10% or above 90% for a
definite low or high. The independent arithmetic model supplies the expected
word. Any pulse or storage failure returns exit code 1 and saves counts
and first examples in `results.json`. Use `--stage-only` to inspect the deck
without starting the transient.

## Check the timing network with transistor loads

The `local_spines` route reconnects each timing leaf to nearby gates.
Both tests below use [layout-derived stronger data cells](../drive/sized.spice)
and [stronger transmitters](../drive/tx_layout.spice) on the same routed
wires. The unchanged gates, slower-reset buffers and timing drivers use
schematic models. The two cases keep the same 152 active cells and
289 loads before the timing changes. Each number is the lower peak in
volts over two launches. For TX 0 this compares the false and true rails.

| Timing | Launch pin 0 | Launch pin 9 | Launch pin 11 | Assist 128 | TX 0 |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Boosted, tapered](evidence/local_probe.json) | 1.533 | 1.603 | 1.604 | 1.559 | 1.504 |
| [Faster ladder, longer pulses](evidence/local_stretch.json) | 1.783 | 1.810 | 1.810 | 1.709 | 1.790 |

The second case passes all 39 active timing pins, 39 data drivers and 34
input pairs. `--drive` changes the NMOS width of the spine inverters after
the first two pairs to 1.30 µm. `--stretch` and `--stretch-tx` add an
inverter pair to the stop input of each logic and transmitter shaper,
respectively. Each added inverter drives 5 µm of modeled local metal.

```sh
python3 -B surfing/extracted/cone.py build/surfing/wires/local_spines \
  --regroup build/surfing/wires/spines --name local_probe --resize-extracted \
  --resize-tx --wide --boost --taper --period 1200 --stop 2750 \
  --gates 448 492 548 549 634 667
python3 -B surfing/extracted/cone.py build/surfing/wires/local_spines \
  --regroup build/surfing/wires/spines --name local_stretch --resize-extracted \
  --resize-tx --wide --boost --taper --drive --stretch --stretch-tx \
  --period 1200 --stop 2750 --gates 448 492 548 549 634 667
```

## Compare the drawn route with edits on the same wires

The [drawn route](../wires/full_raised.json) uses actual cell pins,
20 double-strength timing drivers and seven stronger transmitters.
Both cases below keep all 161 active cells and the 316 additional loads
on paths to gates 511, 515, 548, 591, 633 and 667. The transistor models
include the internal capacitances extracted from each layout.

| Two launches at TT | As drawn | With edits |
| --- | ---: | ---: |
| [Data drivers](evidence/raised_drawn.json) with errors | 7/42 | 0/42 |
| Input pairs with errors | 5/36 | 0/36 |
| Timing pins with errors | 4/42 | 0/42 |
| Lower launch 0 peak (V) | 1.428 | 1.790 |
| False / true peak at gate 511 (V) | 1.577 / 1.577 | 1.828 / 1.829 |
| False / true peak at gate 591 (V) | 1.579 / 1.591 | 1.830 / 1.834 |

The original drivers at 511 and 591 struggle even with more than 180 ps
of overlap on both launches. The [edited cone](evidence/raised_repair.json)
keeps the same wire network. Its lowest active data peak is 1.810 V
at `n269`. Its lowest timing peak is 1.679 V at `f511`.

The complete candidate uses the same changes across the rest of the tile.
`--augment-tx` retains the seven routed upgrades and selects 13 more
transmitters whose heavier rail exceeds 30 fF including estimated input
loads. `--wide-xor` applies the slower buffer reset and delays reset on
single-strength XORs that feed another XOR alongside a buffer. This
changes 788 buffers and 249 XORs with the same cell dimensions. The
timing changes follow the preceding test.

| [Cell area estimate](evidence/raised_area.json) | Area (µm²) |
| --- | ---: |
| Routed cells, including the original timing and transmitter upgrades | 190,224.94 |
| Increase for 408 stronger data gates | 9,454.07 |
| Increase for 13 additional transmitter upgrades | 227.72 |
| Increase for 136 extra timing inverters | 1,361.31 |
| Estimated cells after edits | 201,268.03 |

The drawn core occupies 341,657.68 µm². The estimated cell total uses
LEF dimensions. The larger cells would require a new placement and route.
The experiment keeps the original SPEF and adds 92.64 fF for the local
delay-inverter wires. Rerouting can move the long nets to different
drivers, so the revised circuit's area, timing and pulse margins remain
estimates.

```sh
python3 -B surfing/extracted/cone.py build/surfing/wires/full_raised \
  --regroup build/surfing/wires/spines --name raised_drawn --cells all \
  --resize-tx --boost --period 1200 --stop 2750 --gates 511 515 548 591 633 667
python3 -B surfing/extracted/cone.py build/surfing/wires/full_raised \
  --regroup build/surfing/wires/spines --name raised_repair --cells all \
  --resize-extracted --augment-tx --wide-xor --boost --taper --drive \
  --stretch --stretch-tx --period 1200 --stop 2750 --gates 511 515 548 591 633 667
python3 -B surfing/extracted/run.py build/surfing/wires/full_raised \
  --regroup build/surfing/wires/spines --name raised_candidate --cells all \
  --resize-extracted --augment-tx --wide-xor --boost --taper --drive \
  --stretch --stretch-tx --period 1200 --stage-only
python3 -B surfing/extracted/area.py surfing/extracted/evidence/raised_partial.json
```

The last two commands stage the connected candidate without starting
ngspice and price the recorded changes. To run the full test, omit
`--stage-only` and use a fresh name.

### What the interrupted trace shows

The connected candidate received SIGTERM after the first launch. The
last complete sample is at 1252.5 ps. The first scheduled read is at
2600 ps. All 960 active data rails through level 4, including all 256
partial products, reached 1.62 V. The weakest partial product was `n640`
at 1.774 V. At level 5, 193 of 196 active rails reached 1.62 V before
the trace stopped. Subsequent peaks, reset, later launches and stored
arithmetic remain unverified.

The [prefix reader](prefix.py) reads the original interrupted file and
the annotation captured in `build/surfing/extracted/raised_candidate.log`.
It uses only 282 complete rows of 12,543 values, discards the unfinished
row and records a sample hash. With those build files present, reproduce
the partial evidence from `wave-physical` with

```sh
python3 -B surfing/extracted/prefix.py build/surfing/extracted/raised_candidate \
  | cmp - surfing/extracted/evidence/raised_partial.json
```

## Wire and device accounting

The [translator](network.py) checks the deck against the physical graph
and the SPEF against the [wire report](../wires/report.py). It preserves
the full resistor network, including distinct terminals for the source,
each sink, and each external port. The 20 disconnected outputs have no
wire. `PIN_CAP NONE` leaves gate loading to the transistors.

* `--ideal` uses the original [tile deck](../tile/run.py). Intermediate
  data rails and spine nodes have 1 fF of estimated wire load, receiver
  rails have 3 fF, and the timing tree uses estimated π sections.
* The default removes those estimates before adding distributed SPEF
  elements. Each coupling capacitor contributes its value to ground on
  both sides. `--coupled` on the complete tile instead connects the two
  terminals with one capacitor. The parser checks both SPEF records.
* Both modes retain the explicit padding capacitors on vacant timing
  slots and the 6 fF load at each external Q port. A pad includes the
  missing slot's nominal pin and wire load. The route contributes only
  the interconnect to that pad.
* `--cells logic` replaces the four schematic data cells with their
  [layout-derived models](../layout/rails.spice). `--cells all` adds
  [the inverter, shaper and boundary models](../layout/support.spice).
  These options check that the route used the corresponding LEF files.
  The grouped and fixed-spine proxies use synthetic pins. The drawn
  route uses [raised pin access](../layout/raised.spice).
* `--resize-extracted` uses [layout models of the stronger drivers](../drive/sized.spice)
  in place of the schematic size substitutions. It leaves the original
  interconnect unchanged. If the route already contains widened timing
  cells, `--boost` uses the routed multiplicities and shares the original
  pins across the parallel devices. Their area is already in the route.
