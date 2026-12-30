# Feed the compact surfing layouts

Connect both ends of the vertical met4 and horizontal met5 power stripes.
For the [folded dot](../compact_route/folded/dot4_folded.json), a system
feeding only met5 would send all VDD current through just **16 via4
cuts**. The [640 ps burst](../folded_rc/evidence/routed_tt640.json)
draws 59.59 mA in its busiest period. Sustaining that average would
require at least **24 cuts** at 2.49 mA each, even with perfect sharing.

The [registered route's edge grid](../registered_route/README.md#route-the-folded-tile)
widens both upper layers. Widening met4 also gives the lower stacks more
room for cuts. In the folded-dot estimate, doubling only met5 still
leaves the busiest met1-to-met2 array at 1.42 times its listed limit.

## Connect the folded dot to its routed supply grid

The [680 ps transistor simulation](tt680.json) passes all six words at
1,960 ±20 ps and the [common 2,000 ±20 ps read](../folded_rc/README.md#rerouted-dot).
It clamps the ends of all eight VDD and ten VSS upper stripes inside
the die. At 587.5 ps, `xg88` loses **22.76 mV** of local supply.
Its VDD falls 15.68 mV and its VSS rises 7.08 mV. At that instant
the spread between cells is 22.75 mV. The largest single-period
mean loss is 15.77 mV.

| Six-word TT test at 680 ps | [Ideal rails](../folded_rc/evidence/routed_tt680.json) | [1,443 grid resistors](tt680.json) |
| --- | ---: | ---: |
| Common Q band (ps) | 1,832.5–2,042.5 | 1,857.5–2,058.5 |
| Minimum timing pulse peak (V) | 1.66949 | 1.66089 |
| Minimum data peak (V) | 1.65863 | 1.64647 |
| Highest data reset trough (V) | 0.06738 | 0.07513 |
| Minimum lead of new TX over first previous receiver (ps) | 119.493 | 128.452 |
| Minimum lead of new products over first previous receiver (ps) | 0.667 | 7.676 |
| Source energy per launch including startup and drain (pJ) | 70.122 | 69.389 |

All 1,644 timing-input rises moved later at the fixed 0.9 V crossing.
The median shift was 8.27 ps and the largest was 17.56 ps. The 29 Q
transitions moved by 15.08–24.79 ps. The largest shift was the second
rise of `q8`. The 5 ps maximum simulation step limits how closely to
interpret small differences. The result applies to the standard
burst with held inputs, distributed signal RC, ideal port sources
and the original thresholds. The [flat extraction](../rc_crosscheck/tt680/shared.json),
carry stress, registered boundary and process variation still require
separate power-grid tests.

The [deck builder](connected.py) gives each cell a local VDD and an
explicit return for its MOS terminals and extracted capacitors.
Shorting the rails back to their ideal sources recovers the original
device and signal connections. Signal SPEF ground stays at the global
reference. The resistive mesh responds to the transistor currents at
each timestep. Its resistors dissipate 2.742 pJ over the entire burst.
The lower voltage changes the energy drawn by the devices too. The
model omits supply capacitance and inductance, resistance within the
cells, substrate coupling between local grounds and the external feed
network.

### Check the current through each contact

The [waveform analysis](measure.py) reconstructs branch currents from
the endpoint voltages and resistances. Summed VDD feed current agrees
with the voltage source to within 2 × 10⁻⁹ mA at every saved point.
The maximum absolute period mean reaches 1.862 mA in a five-cut
met1-to-met2 array at (37.26, 48.96) µm on VDD. The array's limit is
1.45 mA. A single via4 at (37.26, 65.28) µm on VDD carries 2.973 mA.
In total, 11 lower arrays and four via4 cuts exceed the listed DC
limits if the busiest period for each branch repeats.

Holding the measured mean current at each physical tap fixed and
solving the original grid again reproduces all 387 × 6 cell-period
losses within 10⁻⁶ mV. This lets us compare proposed stripe changes
without guessing the current split. It omits any change in switching
activity or signal routing caused by the new grid.

| Projected widths at die edges, met4 / met5 (µm) | Largest period mean loss (mV) | Worst via / limit | Worst via4 / limit | Worst met1 / limit |
| --- | ---: | ---: | ---: | ---: |
| 1.6 / 1.6 | 19.01 | 1.284 | 0.959 | 0.950 |
| 1.6 / 3.2 | 16.73 | 1.291 | 0.575 | 0.947 |
| 3.2 / 1.6 | 12.39 | 0.662 | 0.382 | 0.915 |
| 3.2 / 3.2 | 11.07 | 0.666 | 0.247 | 0.913 |

## Compare feed locations on the existing wires

Each [DC solve](results.json) clamps both ends of every selected stripe
to 1.8 V or ground. These endpoints are on the routed stripes inside
the die. The DEF has no package or external supply network. The
table gives the largest local loss of VDD minus VSS in mV, across
all active cells. The met5-only case excites current crowding near
the stripe ends. Feeding only met4 increases the distance current
travels vertically.

| Layout | Period (ps) | Applied mA | VDD / VSS via4 cuts | met5 only | met4 only | Both |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Pad-free dot](../padfree/dot4_padfree.json) | 640 | 59.29 | 25 / 36 | 14.65 | 21.76 | 13.21 |
| [Packed dot](../pack_rows/dot4_pack134.json) | 700 | 55.83 | 16 / 25 | 16.94 | 21.85 | 13.49 |
| [Folded dot](../compact_route/folded/dot4_folded.json) | 640 | 59.59 | 16 / 25 | 18.27 | 23.48 | 14.58 |
| [Registered dot](../readout/registered-dot.json) | 640 | 63.85 | 30 / 42 | 13.56 | 24.96 | 12.51 |
| [Guided 2×2 tile](../compact_repairs/cut2_guide.json) | 640 | 236.89 | 144 / 144 | 31.37 | 57.24 | 23.66 |
| [Registered 2×2 tile](../readout/registered-tile.json) | 624 | 254.69 | 144 / 156 | 30.20 | 60.95 | 23.31 |

The guided tile's weakest [timing pulse](../compact_rc/evidence/guide640_coupled.json)
reaches 1.6312 V on `f1034`, 11.2 mV above the nominal threshold.
With both layers fed, its driver `xp3_1_l5` loses 11.04 mV on VDD.
Ground at the receiving gate `xg1034` rises 9.11 mV. The largest
difference in local rail spans between any assist driver and its
receiver is 14.03 mV. The DC losses identify a sensitive path.
Subtracting them from the ideal peak would ignore changes to the
pulse shape, receiver threshold and timing.

## Change the grid

Keep the stripe centers fixed and extend met4 and met5 to opposite die
edges. The projections below compare 1.6 and 3.2 µm widths on
`cut2_folded`. They use the **placement** and four times the busiest
[folded-dot](current.json) current, 238.35 mA. Shared inputs, final
signal routing and clock skew could change that load.

| met4 / met5 (µm) | Assumed cuts per via / via2 / via3 / via4 array | Worst loss (mV) | Worst via / limit | Worst via4 / limit |
| --- | --- | ---: | ---: | ---: |
| 1.6 / 1.6 | 5 / 4 / 4 / 1 | 29.20 | 1.37 | 1.40 |
| 1.6 / 3.2 | 5 / 4 / 4 / 2 | 21.69 | 1.32 | 0.75 |
| 3.2 / 1.6 | 10 / 8 / 8 / 2 | 20.25 | 0.69 | 0.62 |
| 3.2 / 3.2 | 10 / 8 / 8 / 4 | 15.69 | 0.67 | 0.35 |

At the original widths, feeding the folded tile only through met5
would give 81 VDD cuts with an aggregate limit of 201.69 mA. For
238.35 mA the minimum is 96 cuts. Even with direct feeds on both
layers, the projected 1.6 µm grid has 37 lower arrays and 18 upper
arrays above their limits across VDD and VSS. Wider met4 uses more
routing space. Check the actual generated cut arrays, placement
clearance and signal route before adopting the change.

## Read the model

The [grid reader](grid.py) checks 1 nm DEF units, matches each
instance to its graph master and verifies the met1 supply pins
against the row rails after mirroring. It requires a complete
met1–met4 stack and a via4 at each corresponding same-supply
crossing. It collapses each met2 and met3 landing to one node at
its center. The local met1 load attaches at the center of the
cell pin. The [assembly checks](../assembly/README.md) cover device
and contact geometry separately.

* The two SKY130 technology LEFs are under `$SKY130HD`. They agree on
  met1, met4 and met5 sheet resistance of 0.125, 0.047 and 0.0285 Ω
  per square. `sky130_fd_sc_hd__nom.tlef` supplies the four missing
  cut resistances of 4.50, 3.41, 3.41 and 0.38 Ω. Resistance scales
  with length divided by width for wires and inversely with parallel
  cut count for vias. The original met1–met4 stack totals 2.605 Ω.
* The technology files label `DCCURRENTDENSITY AVERAGE` at 90 °C.
  Wire limits are in mA/µm and via limits are in mA per cut. The
  stimulus is TT at 25 °C. Comparing a repeated short-burst average
  against those limits screens for crowding. It does not predict
  temperature, lifetime or legal peak current.
* The [current integrator](current.py) inverts ngspice's `i(vdd)` sign,
  checks the sample hash, interpolates period boundaries and integrates
  each launch interval separately. Startup and drain outside these
  intervals count toward the energy check. On the guided tile, the
  final four periods draw 232.94–236.89 mA. Averaging over the whole
  5.8 ns gives only 155.94 mA. The sampled peak is 278.84 mA.
  The busiest intervals in the held-out, complement and ±25 mV split
  cases draw 236.17, 234.92 and 236.94 mA respectively.
* The DC model splits the busiest period's current by active cell
  area, with equal return current on each cell's ground pin. Padding
  capacitor proxies draw no direct current. Their charging contributes
  to the measured total. The alternative `both_equal` and
  `die_wide4_equal` cases assign equal current per active instance.
  On the projected folded tile with 3.2 µm met4, this second allocation
  puts 14 met1 segments above the listed average, reaching 1.15 times
  the limit. It exposes sensitivity to the unmeasured current split.
* The sparse solver requires one island per supply and checks every
  interior node, the sum of source currents and resistive dissipation.
  In `results.json`, `worst_branch_nm_ma` gives net, start and end
  coordinates in nm and mA through that wire or via array. The
  `max_ratio` and `above` fields report the highest fraction of the
  listed limit and the number of branches over it, combining both nets.

## Reproduce

From `wave-physical`, use Python 3.10+, NumPy and SciPy. Run the
offline checks before regenerating the [DC report](report.py).
The second command needs the [OpenROAD platform files](../../route/README.md)
and local builds listed in `TRIALS`. It reads each layout without
running OpenROAD. Matching output leaves `cmp` quiet.

```sh
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
python3 -B -m unittest discover -s surfing/power_grid
python3 -B -m surfing.power_grid.report | cmp - surfing/power_grid/results.json
```

To check a new placement with the current of the registered control,
run the following after [building the folded tile](../registered_route/README.md#route-the-folded-tile).
Omit `--placed` for the final DEF. The current remains a projection
when the load case and route differ.

```sh
python3 -B -m surfing.power_grid.report --source tile_reg --placed \
  --trial build/surfing/registered_route/tile_folded_reg
```

For the connected test, build the [folded dot](../compact_route/README.md#route-the-folded-dot-without-padding-capacitors)
and prepare the [simulator and models](../README.md#reproduce).
The first simulation supplies the ideal comparison. The integrator
prints the `folded680` row of [current.json](current.json). The
second simulation uses the same signal circuit with local power pins.

```sh
scratch=$(mktemp -d)
route=build/surfing/compact_route/dot4_folded
python3 -B surfing/folded_rc/run.py "$scratch/ideal" --route "$route" --period 680 --read 1960 --alternate 1950
python3 -B -m surfing.power_grid.current folded680 "$scratch/ideal/trace.raw"
python3 -B -m surfing.power_grid.connected "$scratch/grid" --simulate
python3 -B -m surfing.power_grid.measure "$scratch/grid" "$scratch/ideal/trace.raw" > "$scratch/summary.json"
cmp "$scratch/summary.json" surfing/power_grid/tt680.json
```
