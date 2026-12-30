# Drive the tile from a fixed ring

A [12-cell ring](ring.v) changes frequency with the supply and cell process
without selecting a preset. The [routed estimate](predictions.json) fits
**10 of 14** characterized points for [tile_cm3100](../datapath/README.md).
Four cold points miss setup. Transistor simulations disagree with two of
those misses. The evidence does not support replacing the clock controller.

The start NAND feeds one `dlygate4sd3_1`, six `and2_1` gates with one input
tied high and four `clkinv_2` stages. The layout occupies **146 µm²** before
fillers, including the enable and output gate latches, drivers and tie cells.
This excludes the bridge, tile, wiring between blocks and any lock detector.
The layout has 30 cells, 32 extracted nets and zero reported routing or
antenna violations.

## Compare the models

All four misses occur at −40 °C. Periods are in ps. The last column gives
the shortest and longest consecutive rising-edge intervals observed on the
gated output in short ngspice bursts.

| Cells | Supply | Tile window | Ring NLDM | Ring with extracted cells |
| --- | ---: | ---: | ---: | ---: |
| FF | 1.56 V | 3182–3622 | 3150 | [3267–3269](ff_n40C_1v56.json) |
| SS | 1.40 V | 11544–13257 | 11061 | [12698–12708](ss_n40C_1v40.json) |
| SS | 1.44 V | 9944–11467 | 9602 | — |
| SS | 1.60 V | 6256–7292 | 6227 | — |

[The Liberty calculation](ring.py) propagates alternating edges around
the loop until the falling slew repeats within 0.001 fs. Each delay and
output slew uses [bilinear interpolation](nldm.py) at the input slew and
the sum of polarity-specific pin loads and lumped SPEF capacitance. The
raw driver, mask and output inverter shift the two edges differently.
[The timing check](budget.py) tests both high and low widths at the root
using all 208 leaf checks. It also tests setup over consecutive periods,
next-wave hold, internal and directional separation, and launch timing.
It covers both a drive at root fall and the same delay from receiver zero's
local rising edge. Duration error is 5 ps plus 1000 ppm rounded up, in
addition to the tile's timing uncertainty.

[The transistor runs](pilot.py) use [GDS-derived cells](../cellrc/README.md),
ideal tie levels, the same lumped wire loads and the [bridge and tile
models](../../clock/oscillator/source.py). The enable and gate schedules
set burst length. The loop sets the period. [OpenSTA](retime.py) repeats
tile timing at the largest measured 20–80% rise and fall slew in each burst.
Both gated traces fit. FF leaves 154 ps of setup slack across two periods,
and SS leaves 531 ps on next-wave hold. A further 5% change in clock duration
alone can exhaust those margins.

The raw SS output has a 0.179 V excursion after disable. It crosses 10%
of the supply but stays below 20%. The closed gate blocks it. Each
`result.passed` describes gated tile timing only. Check
`burst.raw.full_swing` separately. Neither these two samples nor the
discrete library sweep establishes continuous tracking, local mismatch
tolerance, startup safety or yield.

## An anchor-only control

[The search](search.py) ranks 1,760 candidate loops on the original three
points using 0.9, 1 and 1.1 fF per internal net. Its winner uses a start NAND,
one `clkdlybuf4s25_1` and ten `and2_1` gates driven at B. At 1 fF its
`held` estimates fit all 11 other in-range libraries. The smallest remaining
period reserve is 15 ps. At FF 1.56 V the library predicts 3208 ps, but
[the transistor burst](held_ff.json) gives 3134–3135 ps, below the 3182 ps
floor. The routed `fixed` design above was subsequently tuned using
additional points and transistor results. Its sweep is a fit check.

## Reproduce the comparison

Run the offline checks from `wave-physical` with Python 3.10+.

```sh
python3 -B -m unittest discover -s pvt/replica
```

To rebuild, use [the lab environment](../../../wave-lab/README.md),
[the tile measurements](../datapath/README.md) and ngspice. Choose fresh
names for the layout and both simulation directories. The layout script
uses the shared route lock. It cuts feedback for placement and skips CTS.
Logs and extracted files stay under `build/pvt/replica/`.

```sh
base=build/pvt/replica
nice -n 10 python3 -B pvt/replica/layout.py example
nice -n 10 python3 -B pvt/replica/search.py "$base/example"
nice -n 10 python3 -B pvt/replica/pilot.py control ff_n40C_1v56 --style held
nice -n 10 python3 -B pvt/replica/pilot.py samples ff_n40C_1v56 ss_n40C_1v40 --route "$base/example"
nice -n 10 python3 -B pvt/replica/retime.py "$base/example" "$base/samples" "$base/checks" ff_n40C_1v56 ss_n40C_1v40
```

Read `predictions.json`, `control/ff_n40C_1v56/measured.json` and each
`checks/<corner>/checks.json` under that base. A new SPEF includes a
new extraction timestamp, which changes its hash.
