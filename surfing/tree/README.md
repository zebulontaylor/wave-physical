# Distribute a traveling assist pulse

[One tap](../pulses/chain.py) drives up to 64 dual-rail gates through
[two inverter stages](tree.py). The inverter pair preserves polarity.
A branch inverter drives four leaves. A leaf drives eight `fast` inputs
or four `surf_tx` launch inputs. Each transmitter occupies two slots.
The dot product uses one spine. The [tile](../tile/run.py) divides each
level across four spines driven from the same clock. Each spine has its
own launch tap and one tap per logic level.

From `wave-physical`, generate a fragment for one tap with Python 3.10+.
Supply one pin per dual-rail gate and a distinct prefix per tree. Include
[`and.spice`](../and.spice) before the fragment and connect the pin names
to the [data cells](../cells/dual.spice).

```python
from surfing.tree.tree import distribute

pins = [f"fast{k}" for k in range(10)]
spice, counts = distribute("tap", "t0_", pins, capacity=64)
assert counts["inverters"] == 10
```

## Load and area

Branch and leaf NMOS widths are 2.3 and 2.4 µm. The PMOS widths are twice
those values. Each branch-to-leaf path uses 25 µm of met4, and each active
pin path uses 10 µm of met2. The nominal π sections split capacitance
equally around the series resistor. The [SKY130 HD](../../route/README.md)
file `sky130hd.rc` gives 0.148128 fF/µm and 0.1567 Ω/µm for met4, and
0.136233 fF/µm and 0.8929 Ω/µm for met2.

The default tree keeps the same inverter count at every level. A capacitor
on the leaf replaces each vacant slot with 3 fF plus the missing pin wire.
With `prune=True`, an empty branch becomes an 8.5 fF capacitor at the tap.
An empty leaf on an active branch becomes a 9 fF capacitor plus the nominal
branch wire load at the branch output. These are input load estimates.

| Graph and option | Branches | Leaves | Pin loads | Padding (fF) | Estimated tree area (µm²) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Dot, padded | 32 | 128 | 484 | 2216 | 3446 |
| Dot, pruned | 22 | 70 | 484 | 506 | 1524 |
| Tile, padded | 136 | 544 | 2000 | 9981 | 15004 |
| Tile, pruned | 88 | 280 | 2000 | 2090 | 6156 |

The [inventory](inventory.py) uses the [graph widths](../../../wave-array/surfing/results.json),
the `tree_inv` [cell footprint](../layout/support.lef) for both strengths,
and the [HD inverter load proxy](../area/estimate.py) rounded up to
double-height sites for each padding capacitor. The table covers the
distribution inverters and padding alone. The spine, shapers, data cells,
clock source, power grid and routing space are separate. The transistor
decks model the padding as linear capacitors.

## Active loads

[The bench](measure.py) connects three taps of a clock-driven spine to 32
transmitters, 64 dual-rail buffers and ten dual-rail XORs. Each transmitter
drives two buffers. Each XOR compares adjacent input bits through one of
the copies. The remaining buffers and the XOR outputs drive 8 fF per rail.
Connected rails have 1 fF of added wire load. The three consecutive words
are `0`, `0xffffffff` and `0xa5a5a5a5`. The clock has 30 ps linear edges
and 50% duty. Only the first tap uses the shorter launch pulse.

Time is in ps. Insertion delay runs from the tap's rising half-supply
crossing to the same crossing at the receiver. Skew is the difference
between the earliest and latest receiver on one launch. The check requires
a complete pulse at 20%, 50% and 80% of supply and a peak of at least 90%
on each timing signal. Each data output must emit exactly the expected
rail sequence and recover before the end of the transient.

| Corner | V | °C | Period | TX insertion | Full bank insertion | Full bank width | Ten-gate skew |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| TT | 1.80 | 25 | 1000 | 121.86–122.15 | 129.18–129.25 | 240.78–241.25 | 1.84 |
| FF | 1.95 | −40 | 700 | 80.68–80.85 | 86.39–86.46 | 152.09–152.47 | 1.83 |
| SS | 1.40 | −40 | 3000 | 312.47–313.66 | 328.03–328.45 | 835.43–837.24 | 12.64 |

In the nominal TT run the buffer inputs arrived 20.46–20.69 ps before
their assist. At each XOR the later input arrived 44.69–48.39 ps before
its assist. The minimum overlap of the two XOR inputs was 161.28 ps.
The bench checks this overlap at half supply. Its XORs take both inputs
from the first half of the buffer bank, so they do not exercise a join
between the two halves.

Two separate tests perturb the 64-buffer bank. The threshold test shifts
`delvto` by −25 mV for NMOS and +25 mV for PMOS in the first branch and
its four leaves. It applies the opposite signs in the second half. The
wire test scales all branch and pin lengths by 0.5 in the first half
and 1.5 in the second. The table gives the maximum pin skew in ps over
three launches. These deterministic perturbations have no assigned
probability.

| Corner | Matched | Opposite threshold shifts | Unequal wire lengths |
| --- | ---: | ---: | ---: |
| TT | 0.011 | 8.862 | 32.251 |
| FF | 0.054 | 4.761 | 22.284 |
| SS | 0.008 | 44.444 | 77.375 |

In the pruning test, the ten-gate tap needs only one branch and two
leaves. Its maximum skew was 2.01 ps at TT, 2.14 ps at FF and 12.20 ps at
SS. At SS the latest pin rose 350.87 ps after its tap, versus 341.94 ps
with full padding. The two fully occupied trees did not change.
All twelve transients delivered the expected data rails. These short
tests do not establish a minimum period or verify the pruned arithmetic
tile.

## Check the fixed pin loads

[The calibration](calibrate.py) replaces the switching banks above with
capacitors while keeping the spine, trees, padding and wires. It repeats
the test at TT with [extracted timing devices](../layout/support.spice)
and [extracted data gates](../layout/raised.spice). The active trials
check the same data rail sequence as the three-bank bench. The
[measurements](calibration.json) report medians over the three launches
and all pins in each bank. Insertion runs from the shaper to the receiver.

| Timing devices | Sink model | TX insertion (ps) | Buffer insertion (ps) | XOR insertion (ps) |
| --- | --- | ---: | ---: | ---: |
| Schematic | Switching gates | 121.97 | 129.20 | 129.35 |
| Schematic | 6 fF TX, 3 fF logic | 124.66 | 131.67 | 131.67 |
| Extracted | Switching gates | 138.84 | 161.51 | 160.50 |
| Extracted | 6 fF TX, 3 fF logic | 134.55 | 141.42 | 141.42 |
| Extracted | Fixed loads plus sink metal | 141.84 | 163.25 | 168.07 |

With extracted cells the simple load estimate understates insertion by
20.1 ps at the buffer bank. The `--pin-metal` test [sums capacitors](pins.py)
incident on each `fast` or `launch` terminal and grounds their other ends.
This adds 1.628 fF to each transmitter, 2.512 fF to a buffer and 3.034 fF
to an XOR. The correction reduces the maximum insertion error to 7.6 ps,
but it still overstates the minimum XOR peak by 57 mV. Coupling to the
data nodes depends on their switching. Use a connected simulation to check
the result near a voltage or timing limit.

## Timing wires from a tile route

[The timing-only deck](routed.py) uses the [route proxy](../wires/build.py)
at TT, 1.8 V and 25 °C. It reconnects all transistor-level spines, shapers
and distribution inverters to their individual SPEF pins. It keeps each
wire resistor, ground capacitor and coupling capacitor between timing nets.
Couplings to the omitted data path go to ground. A 3 fF capacitor stands
in for a gate's `fast` input and 6 fF for a transmitter's launch input.
The graph supplies the pin names and assignments. An ideal port source
drives two 1 ns cycles. This experiment tests assist delivery independently
of data switching, receiver capture and supply noise.

All 2,000 pins received both pulses on the [grouped route](grouped.json).
The last 40 assist pins rose 2011–2426 ps after their respective launches.
Both pulses could therefore be present while the final assist arrived
after the intended two-cycle read. Arrival differences along data edges
ranged from 55.8 to 277.8 ps. Logic at that edge can still evaluate before
its timing pulse. Check the [per-pin replay](../../../wave-eda/surfing/proxy.py)
before drawing conclusions about data timing.

Fixing the [spine positions](spines.json) reduced the final delay range to
1714–1769 ps, but 32 transmitters missed both pulses. Another 32 transmitters,
eight gates and two timing taps had peaks below 90% of supply. At tap
`b2_0` the second peak was 1.18 V. The summary excludes failed pins
from delay and skew calculations and preserves their raw crossings.
A shorter final delay cannot compensate for missing launches.

### Repeat drivers on the loaded nets

Two trials add complete shapers and inverters in parallel at the same
pins on the fixed-spine route. Every timing tap and pin reached 90% on
both launches. The transmitter widths were 153–172 ps. Increasing the
load budget per shaper removes 22 copies, reducing the gate load on
the spine. Skew across all four trees on the final level fell by 81 ps.

| Logic tap budget | Added shapers | Added inverters | Added area (µm²) | Final assist delay (ps) | Final level skew (ps) |
| --- | ---: | ---: | ---: | ---: | ---: |
| [48 fF](spines_boost.json) | 29 | 16 | 853.3 | 1774–1954 | 180.5 |
| [65 fF](spines_boost65.json) | 7 | 16 | 357.8 | 1732–1833 | 99.4 |

`--boost` computes driver counts from the sink pins toward the tap to
include the input capacitance of each new copy in the upstream estimate.
For each driver it adds the SPEF total to a pin load estimate, divides by
the budget below and rounds up. The leaf calculation reserves eight 3 fF
slots. At the branch it uses 9 fF per leaf inverter. At the shaper it uses
8.5 fF per branch inverter. The limits are sizing choices for these trials.

| Per-copy load budget (fF) | Leaf | Branch | Shaper |
| --- | ---: | ---: | ---: |
| Short transmitter pulse | 40 | 55 | 25 |
| Logic assist | 64 | 80 | 48, 64 or 65 |

The [footprints](../layout/support.lef) price the copies at their
individual sizes. Both experiments retain the original SPEF and omit
additional wiring and placement changes. Measure the repaired network
again after placement before using these timings as a layout result.

### Include the timing cells' internal parasitics

Replacing the timing cells with [layout-extracted versions](spines_boost65_layout.json)
on the 65 fF trial preserved every pulse. It moved the last level to
2012–2138 ps after launch, again past the two-cycle target. This
sensitivity test uses the same external wires and pin locations as
the schematic trial. It includes cell diffusion and internal metal loads
on the timing path. The data pins still use fixed capacitances.

### Speed up the spine and check pulse width

The same inverter ladder determines both arrival time and pulse width.
`--double-spine` adds a parallel inverter at each ladder stage starting
with `neg2` and `clk3`. The tile needs 136 copies, or another 1361.3 µm².
The table uses the 65 fF driver budget. Every pin crossed half supply
twice on its rising edges. Weak pins and taps peaked below 1.62 V on
at least one launch. The last level's range covers only passing pins.

| Timing devices | Weak taps | Weak pins | Minimum pin peak (V) | Final assist delay (ps) | Final assist width (ps) |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Schematic](spines_boost65_double.json) | 6 | 245 | 0.969 | 1446–1502 | 158–174 |
| [Extracted](spines_boost65_layout_double.json) | 1 | 91 | 1.338 | 1688–1768 | 190–217 |

### Delay the falling edge locally

`--stretch` inserts two inverters with 0.7 µm NMOS width in series on each
logic tap's stop input. The pair uses the delayed edge from the spine
and adds a local delay, leaving the transmitter pulse alone. Parallel
shapers at the same tap share a pair. Each added inverter drives a
lumped 5 µm met2 load of 0.681 fF along with its receivers. The 128
extra inverters cost 1281.2 µm². Including the 65 fF driver sizing and
the doubled ladder brings the total increase to 3000.4 µm².

The [schematic trial](spines_boost65_double_stretch.json) delivered two
pulses above 90% of supply to all 2000 pins and 68 taps. The shortest
interval below 10% of supply between pulses was 562.98 ps. The final assist
rose 1431–1489 ps after launch with widths of 233–245 ps. The downstream
assist still preceded the upstream assist on six data connections over
both launches. All six start on leaf `p3_5_l3`. The largest reversal
was 15.5 ps between `f1136` and `f1308`.

With [extracted timing cells](spines_boost65_layout_double_stretch.json),
the weakest pin peaked at 1.758 V. All taps and pins passed the amplitude
check with at least 487 ps below 10% of supply between pulses. The final
assist rose 1671–1737 ps after launch with widths of 288–299 ps. Only the
connection between `f1136` and `f1308` showed a reversal, by up to 9.4 ps.

The load estimate for `b3_5` is 64.19 fF. A 64 fF budget adds one
shaper at that tap, increasing the total extra area to 3022.9 µm².
With this change every downstream assist rose after its upstream assist
on both launches, across all 3104 data connections. The margin reached
its minimum between `f963` and `f1160`.

| Timing devices, 64 fF | Minimum separation (ps) | Final assist delay (ps) | Final assist width (ps) |
| --- | ---: | ---: | ---: |
| [Schematic](spines_boost64_double_stretch.json) | 4.33 | 1431–1496 | 233–245 |
| [Extracted](spines_boost64_layout_double_stretch.json) | 11.10 | 1671–1746 | 288–300 |

These changes keep the original external SPEF. The extra cells and their
short local wires need placement and extraction to establish routed
timing. Check both timing and data after changing the pulse widths.

### Vary the threshold across the tile

The [split test](spines_boost64_double_stretch_split.json) raises the
threshold magnitude by 25 mV on the ladder inverters of spines 0 and 1
and lowers it by 25 mV on spines 2 and 3. It includes the parallel copies.
The simulation reads back all 576 `delvto` overrides. The shapers,
distribution inverters and pulse extension circuits keep their nominal
thresholds. This is a deterministic stress case.

All taps and pins still crossed half supply on both launches, but the
second launch failed the 90% check at `f48` through `f51`. The minimum
peak was 1.618 V. Final-level skew rose from 65 to 84 ps. The nominal
positive separation between adjacent assists does not rule out a weak
pulse under variation.

### Place the drivers near their loads

The [local placement](../grouping/README.md) shortens tap wires at the
expense of longer branch wires. These matched unboosted runs use the
same 3 fF and 6 fF pin loads as the original timing-only route tests.

| Placement | Timing devices | Weak pins | Weak taps | Final assist delay (ps) | Final level skew (ps) |
| --- | --- | ---: | ---: | ---: | ---: |
| [Free spines](local.json) | Schematic | 0 | 0 | 1981–2384 | 403 |
| [Fixed spines](local_spines.json) | Schematic | 72 | 0 | 1707–1744 | 36 |
| [Fixed spines](local_spines_layout.json) | Extracted | 40 | 0 | 1983–2018 | 35 |

On the fixed-spine layout the schematic timing devices left all 64
transmitter inputs and eight first-level gates below 90% of supply.
With extracted cells 32 transmitters and the same eight gates failed.
The shortest tap wires alone did not fix the loaded outputs.

Adding [20 parallel drivers](local_spines_boost_taper.json) and slowing
the first two inverter pairs to 0.8 µm NMOS width reduced the weak
pin count to eight transmitters. The new drivers comprise three shapers
and 17 inverters, or 280.3 µm² using the drawn cell sizes. With
[0.7 µm launch pairs and 1.3 µm later pairs](local_spines_boost_taper70_drive.json)
the weakest transmitter input reached 1.637 V. Eight third-level
pins then fell below 90% of supply. The [wider inverter](../layout/drive.py)
uses the same pin locations and area as the 0.95 µm cell.

With [0.8 µm launch pairs and 1.3 µm later pairs](local_spines_boost_taper_drive.json),
eight transmitter inputs and eight third-level pins missed the amplitude
limit. Keeping the original 0.95 µm launch pairs and
[delaying the falling edge at all 68 taps](local_spines_boost_drive_stretch_tx.json)
restored all 2000 pins above 1.74 V. The last assist rose 1516–1547 ps
after launch. The minimum separation along a data connection was 28.85 ps
and the shortest interval below 10% of supply was 575.53 ps. The 20
driver copies and 136 local inverters cost 1641.6 µm² in total. These
timings use the existing placement with extra devices on unchanged nets.

### Check the routed shapers and drawn pins

The [full route](../wires/full_raised.json) includes drawn signal pins,
three double-strength shapers, 17 double-strength tree inverters and
seven stronger transmitters. It occupies 190224.94 µm² of cell area,
including the timing driver changes. The runs below use its SPEF, the
extracted timing cells and the `--pin-metal` load model. They still omit
data transitions. The table counts a weak pin once if either pulse
falls below 90% of supply.

| Timing configuration | Weak pins | Lowest pin peak (V) | Final assist delay (ps) |
| --- | ---: | ---: | ---: |
| [Routed 0.95 µm ladder](full_raised_layout_metal.json) | 32 | 1.400 | 2038–2104 |
| [First two pairs at 0.7 µm](full_raised_layout_taper70_metal.json) | 16 | 1.581 | 2079–2150 |
| [First six pairs at 0.7 µm, rest at 1.3 µm](full_raised_layout_taper70p6_drive_metal.json) | 21 | 1.590 | 1989–2050 |
| [Three widths, no extra cells](full_raised_layout_profile70-70-70-70-95-95-115_metal.json) | 0 | 1.626 | 2005–2074 |
| [0.8 µm then 1.3 µm, all pulses extended](full_raised_layout_taper_drive_stretch_tx_metal.json) | 0 | 1.675 | 1783–1827 |

In the first row, 16 transmitter inputs and eight pins each at levels 1
and 3 failed. Slowing the first two pairs restored the launch inputs.
Slowing six pairs restored the first three levels, but driving the rest
at 1.3 µm left weak pulses at levels 7, 12 and 16. Eight of the 40 pins
at the last level are therefore absent from that row's delay range.
These width substitutions leave the cell footprints and signal pins
unchanged.

The three-width trial uses 0.7 µm for the first four pairs, 0.95 µm for
the next two and [1.15 µm](../layout/taper.spice) for the remaining 13.
All 6208 assist comparisons passed with at least 52.66 ps between
successive assists on a data connection. The weakest peak at `f1012`
exceeded the threshold by just 6.3 mV. The final assist arrived after
the two-cycle read time even on the earliest path.

Applying the [same threshold split](full_raised_layout_profile70-70-70-70-95-95-115_split_metal.json)
to all 304 transistors in the four ladders left 15 weak pins on levels 5
and 7. The minimum peak was 1.617 V and the final skew rose from 68.81
to 189.86 ps. All pins still crossed half supply on both launches.

The last row adds 136 local inverters to the routed network without
rerouting their new connections. This adds 1361.3 µm² of device area.
Its minimum measured separation between adjacent assists was 26.01 ps.
The shortest low interval was 461.94 ps. The test demonstrates the effect
of extending both launch and logic pulses on this load model. These
estimates use the `full_raised` placement and data pin sizes. A route
with wider data cells or explicit delay inverters has different loads.
For such a route the deck reads `physical_kinds` and `stretch_taps` from
the new graph and uses the extension wires from its SPEF.

## Reproduce

From `wave-physical`, run the offline checks and area recount.

```sh
python3 -B -m unittest discover -s surfing/tree
python3 -B surfing/tree/inventory.py
```

To rerun the active-load transients, install ngspice with KLU and follow
the [SKY130 model instructions](../README.md#reproduce).

```sh
python3 -B surfing/tree/measure.py
cmp surfing/tree/results.json build/surfing/tree/results.json
python3 -B surfing/tree/calibrate.py
cmp surfing/tree/calibration.json build/surfing/tree/calibration.json
```

The [saved measurements](results.json) use ngspice 45.2. Inspect the decks,
logs and binary traces under `build/surfing/tree/<corner>_<case>/`. Pass
`--read` to repeat measurement on the matching traces.

For the extracted timing networks, [generate the proxy routes](../wires/README.md#run-a-placement)
first. Each command reads `graph.json` and `routed.spef` under
`build/surfing/wires/<route>/` and writes `results.json` and the transient
files under `build/surfing/tree/<route>/`.

```sh
python3 -B surfing/tree/routed.py grouped
python3 -B surfing/tree/routed.py spines
python3 -B surfing/tree/routed.py spines --boost
python3 -B surfing/tree/routed.py spines --boost --tap-budget 65
python3 -B surfing/tree/routed.py spines --boost --tap-budget 65 --double-spine
python3 -B surfing/tree/routed.py spines --boost --tap-budget 65 --double-spine --stretch
python3 -B surfing/tree/routed.py spines --boost --tap-budget 64 --double-spine --stretch
python3 -B surfing/tree/routed.py spines --boost --tap-budget 64 --double-spine --stretch --split
python3 -B surfing/tree/routed.py local
python3 -B surfing/tree/routed.py local_spines
python3 -B surfing/tree/routed.py local_spines --layout
python3 -B surfing/tree/routed.py local_spines --boost --taper
python3 -B surfing/tree/routed.py local_spines --boost --taper --front 0.7 --drive
python3 -B surfing/tree/routed.py local_spines --boost --taper --drive
python3 -B surfing/tree/routed.py local_spines --boost --drive --stretch --stretch-tx
```

A boosted run appends `_boost`, `_boost64` or `_boost65` to the output directory.
If the routed graph already contains parallel drivers, omit `--boost`.
The simulator checks their counts against the named physical cells.
Pass `--layout` to include the extracted [inverters and shapers](../layout/support.spice)
and their [parallel variants](../layout/boost.spice). The [directory helper](routed.py)
appends the timing options to the route name. For example, the last
command writes to `build/surfing/tree/local_spines_boost_drive_stretch_tx/`.

For the [drawn route](../wires/README.md) with physical parallel drivers,
run the same tool with the extracted cells and sink metal.

```sh
python3 -B surfing/tree/routed.py full_raised --layout --pin-metal
python3 -B surfing/tree/routed.py full_raised --layout --pin-metal --taper --front 0.7
python3 -B surfing/tree/routed.py full_raised --layout --pin-metal --taper --front 0.7 --pairs 6 --drive
python3 -B surfing/tree/routed.py full_raised --layout --pin-metal --profile 70 70 70 70 95 95 115
python3 -B surfing/tree/routed.py full_raised --layout --pin-metal --profile 70 70 70 70 95 95 115 --split
python3 -B surfing/tree/routed.py full_raised --layout --pin-metal --taper --drive --stretch --stretch-tx
```

`--profile` gives each inverter pair's NMOS width in units of 10 nm.
The final width repeats to the end of the ladder. All four spines use
the same profile.

A route report lists failed pins and taps even when ngspice completes.
Inspect `bad_pins` and `bad_taps` before using any delay row. SPEF timestamps
can change the reported input hash on a rebuild.
