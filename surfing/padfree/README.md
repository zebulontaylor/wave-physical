# Remove the timing-tree padding

The [rerouted dot at TT](evidence/routed_tt620.json) passes six launches
**620 ps apart** without timing-tree capacitors. All six sums read
correctly at three periods (1,860 ps) and both ±20 ps offsets.
On all five handoffs, all 64 new partial products rise before the
first previous result reaches a receiver. The minimum lead is 11.345 ps.

## Compare the same 640 ps launch period

Start from the [Tight dot](../compact_rc/README.md#generated-cells-with-routed-wires)
with 28 timing-tree capacitors. The first test removes only their
combined 500.53574 fF. The second also removes their footprints and
routes all nets again at the same active cell and port positions.

| TT at 640 ps | Common Q band (ps) | Lowest assist peak (V) | Highest data trough (V) | Minimum TX lead (ps) | Minimum product lead (ps) | VDD energy per launch (pJ) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Padded](../compact_rc/evidence/tight640_coupled.json) | 1,847.5–1,982.5 | 1.69524 | 0.04645 | 129.494 | 26.366 | 68.123 |
| [Stubs only](evidence/stubs_tt640.json) | 1,787.5–1,962.5 | 1.70905 | 0.04854 | 109.126 | 6.461 | 67.523 |
| [Rerouted without pads](evidence/routed_tt640.json) | 1,787.5–1,962.5 | 1.72440 | 0.02446 | 120.675 | −5.532 | 67.784 |

The fixed reads at 1,900, 1,920 and 1,940 ps give 0, 900, 123,
552, 471 and 471 in all three cases. Lead time runs from the last new
transmitter or partial product to the first previous receiver input
at half supply. After rerouting, 319 of 320 new partial products rise
before the first old receiver. On handoff 4 one product rises 5.532 ps
later. All 64 beat the last old receiver on every handoff. The closest
product leads in both unloaded runs are comparable to the 5 ps maximum
simulation step.

The [runner](run.py) uses the [coupled dot checker](../compact_rc/dot.py)
for all driver and receiver pulses, assist and tap peaks, inter-pulse
reset, input stability and stored bits. It requires the specified read
and both ±20 ps offsets inside one common Q band. On each handoff, the
last new transmitter must precede the first old receiver, with at least
one old arithmetic gate high throughout the new transmitter rises.
Energy includes startup and drain, divided by six launches. Ideal
boundary sources and external registers are excluded.

The [pad-free route](dot4_padfree.json) keeps the 387 active cells
and drops 362.848 µm² of reserved sites. Cell area falls from
13,207.6672 to 12,844.8192 µm². The 23,962.9824 µm² of rows stay fixed.
OpenROAD reports zero router violations. On the [assembled masks](../assembly/padfree.json)
Magic reports two metal 3 spacing markers between `t145` and `p0_2_l3`
with its default square distance rule. Magic with Euclidean distance
and KLayout each report zero markers.

These simulations combine the generated cell models with OpenRCX
signal wires. The new SPEF connects 754 loaded nets and 1,529 sinks,
with 2,121 resistors and 6,892 explicit coupling capacitors. OpenRCX
skipped a loop at `xrx4/clear` on both routes. All ten reset inputs
remain connected, but the reset wire load omits that segment. The
burst tests initial reset only.

## Shorter periods on the rerouted dot

At [620 ps](evidence/routed_tt620.json) the common Q band spans
1,787.5–1,942.5 ps. The 1,860 ± 20 ps reads leave at least 52.5 ps
to the nearest band edge. The minimum transmitter lead is 141.374 ps
and at least 46 old arithmetic outputs stay high throughout each new
partial product rise spread. The weakest assist reaches 1.68319 V
and the worst data trough reaches 0.03403 V. VDD energy averages
66.934 pJ per launch.

At [600 ps](evidence/routed_tt600.json), all 320 new partial products
beat the first previous receiver by at least 29.194 ps. The six sums
pass at the [padded dot's](../compact_rc/evidence/tight600_coupled.json)
1,900 ± 20 ps read. The common band spans 1,787.5–1,922.5 ps, leaving
2.5 ps above the latest read. The weakest assist reaches 1.63202 V
and the worst data trough reaches 0.06945 V. VDD energy falls from
66.151 to 65.971 pJ per launch.

At this period a three-cycle read works only without the full guard.
All bits agree at 1,800 and 1,820 ps. At 1,780 ps, `q8` fails on
the fifth word. The [summary](evidence/routed_tt600.json) records the
three-cycle checks separately from the specified read.

## Other process corners

Both other corners pass with the wire stubs retained. The period and
read delay match the [padded cases](../compact_rc/README.md#generated-cells-with-routed-wires)
at each corner. Both use a 70 ps input offset and −40 °C.

| Corner | Period (ps) | Read ±20 ps | Common Q band (ps) | Lowest assist peak (V) | Highest data trough (V) | Minimum TX lead (ps) | Minimum product lead (ps) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [FF, 1.95 V](evidence/stubs_ff460.json) | 460 | 1,250 | 1,129.5–1,301.5 | 1.86954 | 0.03512 | 19.558 | −42.156 |
| [SS, 1.40 V](evidence/stubs_ss2160.json) | 2,160 | 6,070 | 5,768–6,234 | 1.36883 | 0.01108 | 134.017 | −235.999 |

At FF the transmitter lead falls from
[32.578 ps](../compact_rc/evidence/tight460_ff.json) to 19.558 ps.
On the first FF handoff, one previous result reaches its receiver
before any new partial product rises. In both corners all 64 new
products rise before the last old receiver on every handoff.
Both corners read too late at exactly three periods.

## Four dots with the wire stubs retained

The [guide-repaired tile](../compact_repairs/README.md) passes six
40-bit results **640 ps apart** with the 112 lumped capacitors removed.
The circuit loses 2,002.14296 fF. The extracted wires, including the
stubs, and 1,451.392 µm² of reserved sites stay in place. The 1,548
active cells occupy 51,379.2768 µm².

| TT at 640 ps | Common Q band (ps) | Lowest assist peak (V) | Highest data trough (V) | Minimum TX lead (ps) | Minimum product lead (ps) | VDD energy per tile launch (pJ) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Padded](../compact_rc/evidence/guide640_coupled.json) | 1,882.5–1,967.5 | 1.63120 | 0.05595 | 110.156 | 6.799 | 271.341 |
| [Stubs only](evidence/guide_tt640.json) | 1,847.5–1,947.5 | 1.62489 | 0.05958 | 87.475 | −16.027 | 270.082 |

The last guarded read at 1,940 ps leaves only 7.5 ps before the
unloaded tile's common band ends. Assist pin `f1018` clears the 90%
peak threshold by 4.89 mV. Across all five handoffs 1,241 of 1,280
new products rise before the first old receiver and all rise before
the last. At least 210 old arithmetic outputs remain high throughout
each new transmitter rise spread.

## Repeat the comparison

From `wave-physical`, prepare [the generated dot route](../compact_route/README.md#generate-the-cells-and-route-a-dot)
and ngspice models first. Use fresh output directories.

```sh
routes=build/surfing/compact_route
scratch=$(mktemp -d)
python3 -B surfing/padfree/run.py "$scratch/tt640" --route "$routes/dot4_tight" --stubs --period 640 --read 1920
python3 -B surfing/padfree/run.py "$scratch/ff460" --route "$routes/dot4_tight" --stubs --corner ff --period 460 --read 1250
python3 -B surfing/padfree/run.py "$scratch/ss2160" --route "$routes/dot4_tight" --stubs --corner ss --period 2160 --read 6070
```

Each run writes the deck, `run.log`, `trace.raw`, `results.json` and
`summary.json` in its output directory. With `--stubs`, the summary
records the deck hashes before and after removing the loads.
The checker returns 1 on a failed burst, even when another read phase
would work.

To remove the physical stubs, run these commands in the same shell
with the [routing environment](../../route/README.md). Add `--inputs-only`
to the first command to inspect the pad-free netlist before routing.

```sh
python3 -B surfing/padfree/route.py "$routes/dot4_padfree"
python3 -B surfing/padfree/run.py "$scratch/routed_tt640" --route "$routes/dot4_padfree" --period 640 --read 1920
python3 -B surfing/padfree/run.py "$scratch/routed_tt620" --route "$routes/dot4_padfree" --period 620 --read 1860
python3 -B surfing/padfree/run.py "$scratch/routed_tt600" --route "$routes/dot4_padfree" --period 600 --read 1900
python3 -B -m unittest discover -s surfing/padfree
```

After [preparing the guide route](../compact_repairs/README.md#reproduce-the-comparison),
replay the tile with the same extracted wires and the capacitors removed.

```sh
python3 -B surfing/padfree/run.py "$scratch/guide_tt640" --route "$routes/cut2_guide" --stubs --period 640 --read 1920
```

To inspect a four-way replication before routing it, run

```sh
python3 -B surfing/padfree/route.py "$routes/tile_padfree" --tile --source dot4_padfree --inputs-only
```

The generated `tile_padfree/graph.json` describes 1,548 active cells
and 6,116 sink pins. A tile with those pins needs its own extraction.
