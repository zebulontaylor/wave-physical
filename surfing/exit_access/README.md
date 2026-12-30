# Check metal 2 pin access before signal routing

Use [survey.py](survey.py) to compare generated, double-height Folded
placements on the SKY130HD grid. It needs the compiler graph, LEF,
technology hash and a `placed.def` with power connected. Pass a previous
detailed-routing report to inspect those same coordinates in every
placement. Omit `--markers` for a new block.

## TX2 routing pressure

All ten markers in pass 49 of the [timed-out TX2 dot](../compile_route/evidence/executions/dot4_tx2_lead2.json)
fell in one 6.90 µm wide column around the VSS stripe at x = 105.11 µm.
The router reported six shorts and one spacing error on metal 2, plus
three shorts on metal 3. Nine markers were in bins with no uninterrupted
vertical metal 2 track after accounting for signal pins, cell obstructions
and power. The [same bins in the retry](evidence/survey.json) have more space.

| Bin (x, y) | Original markers | Signal pins, first → retry | Free vertical M2 tracks, first → retry |
| --- | ---: | ---: | ---: |
| (15, 7) | 2 | 9 → 5 | 0 → 2 |
| (15, 9) | 4 | 16 → 1 | 0 → 9 |
| (15, 10) | 3 | 11 → 5 | 0 → 5 |
| (15, 11) | 1 | 6 → 8 | 1 → 3 |

The [retry](../compile_route/evidence/routes/dot4_tx2_spread.json) finished
with zero router markers using the original Folded pins. Its placement and
guide choices changed together. Track counts describe straight paths
through a bin. A router can still use jogs or change layers. The later
[Magic square-distance check](../assembly/README.md#tx2-dot-and-metal-3-jog-repair)
covers a different corner in the completed route.

From `wave-physical`, replay both placements offline with

```sh
out=build/surfing/exit_access
mkdir -p "$out/replay"
tar -xJf surfing/exit_access/evidence/dot4_tx2_lead2.tar.xz -C "$out/replay"
tar -xJf surfing/compile_route/evidence/routes/dot4_tx2_spread.tar.xz -C "$out/replay"
first="$out/replay/dot4_tx2_lead2"
retry="$out/replay/dot4_tx2_spread"
python3 -B -m surfing.exit_access.survey "$first" "$retry" \
    --markers "$first/drc.rpt-49.rpt" --out "$out/survey.json"
cmp "$out/survey.json" surfing/exit_access/evidence/survey.json
python3 -B -m surfing.exit_access.view "$retry" "$out/exit.svg"
python3 -B -m unittest discover -s surfing/exit_access
```

## Move pins away from blocked exits

The [access estimate](tracks.py) counts left and right paths from each
pin along metal 3 to the nearest metal 4 track clear of power. The via
must fit before the next different signal on the same track. It reserves
1,265 nm from an M4 stripe centre and 655 nm from the neighbouring via
centre. It projects the stripes through all rows and ignores competition
between signal wires. A blocked exit means this simple path needs a
detour. The count cannot predict whether detailed routing will finish.

The optional [pin generator](stagger.py) starts with the same transistor
schematic and [Folded layout](../cell_shrink/folded.json). It tries moving
each M2 pad one M3 track up or down while preserving its conductor,
spacing and cell outline. It takes the move that removes the most blocked
pin positions across 118 site offsets of the power and M4 grids. Each pad
can move once. The search uses only pins within the master. The placement
survey then includes neighbours across cell boundaries.

Only `sxor3` changes. The generator shifts `ct` down 680 nm and `cf`
up 680 nm, reducing the isolated master's blocked pin positions from 28
to 3. The [new extraction](stagger.json) adds 0.13002 fF of incident wire
capacitance on `ct` and 0.09034 fF on `cf`. Each cell passes the Magic
readback, transistor comparison and access checks. The mirrored 20-cell
array has zero KLayout markers.

On the retry placement, `xg138:ct` lies under the supply stripe at
x = 50.83 µm. The two nearest clear M4 tracks lie beyond other pins.
Moving `ct` down one track lets it reach M4 at x = 49.22 µm. The
[drawing](view.py) selects a pin from the placement and shows the
candidate path before signal routing.

![Metal 3 access from the same XOR input before and after moving its landing](evidence/exit.svg)

| Fixed placement | Blocked exits, Folded → stagger | Change in estimated external wire capacitance |
| --- | ---: | ---: |
| First | 19 → 2 | +1.186 fF |
| Retry | 16 → 0 | +0.445 fF |

These are placement estimates for 2,244 signal pins. The [experimental
LEF](stagger.lef) and [extracted cells](stagger.spice) require a new route
and timing run. The original control cells are unchanged.

## Check all pin vias simultaneously

The [access fixture](fixture.py) places an M2M3_PR via with a 280 × 370 nm
M2 landing on every signal pin at once. Each 740 × 330 nm M3 stub meets
minimum area independently. KLayout reads the resulting GDS back and
checks the via and both ends of each stub. Every signal must remain
isolated from every other signal and both power nets.

Both the [original first placement](evidence/dot4_tx2_lead2_access.json)
and [staggered retry placement](evidence/dot4_stagger_access.json) pass
default Magic and KLayout with 2,290 isolated conductors, including 44
boundary pins and two supplies. The minimum gap between M3 stubs is
640 nm on one track and 350 nm across tracks. This verifies access to M3
before adding signal wires.

Use the [cell tools](../layout/README.md#rebuild-and-check) and the shell
variables from the replay above. The [projection](preview.py) requires
a new destination. It preserves the source circuit and placement, updates
the pin geometry and omits all routed signal metal.

```sh
python3 -BS surfing/exit_access/stagger.py "$out/stagger"
cmp "$out/stagger/stagger.json" surfing/exit_access/stagger.json
python3 -B surfing/assembly/placed.py "$first" --keep-gds --out "$out"
python3 -B surfing/exit_access/check.py "$first" "$out" --out "$out/first_access"
python3 -B -m surfing.exit_access.preview "$retry" "$out/dot4_stagger"
python3 -B surfing/assembly/placed.py "$out/dot4_stagger" --keep-gds --out "$out"
python3 -B surfing/exit_access/check.py "$out/dot4_stagger" "$out" --out "$out/stagger_access"
```

Each successful check prints `2244 verified signal exits` and writes
`access.json`, `access.gds` and `access.lyrdb` under the selected output.
The [projection hashes](evidence/dot4_stagger_projection.json) link the
two sets of layout inputs to the same placement and SPICE source.
