# Check all 40 stored outputs with routed signal wires

The [full-tile bench](run.py) drives the compact 2×2 unsigned tile with
held 64-bit inputs and checks four 10-bit sums. Each word arrives one
period after the last. A shared root clock drives all four timing
chains with 30 ps transitions. Each changing data input ramps for 30 ps
centered 70 ps after the root's rising midpoint unless noted otherwise.
The input must settle at the transmitter before its local launch pulse
and stay valid until the pulse falls.

**At 700 ps spacing, both six-word bursts pass with the narrower
final buffers.** The simulated launch rate is 1.429 billion tiles per
second at TT, 1.8 V and 25 °C. The 1,580 cells occupy 59,076.6592 µm².
The two bursts test specific inputs with ideal supplies. They leave
other data patterns, variation and process corners unverified.

## Consecutive launches

| Trial | Words | Period (ps) | Read delay with ±20 ps guard (ps) | VDD energy per launch (pJ) | Electrical checks |
| --- | ---: | ---: | ---: | ---: | --- |
| [Estimated wires](evidence/nominal.json) | 3 | 480 | 1,570 | 206.58 | Pass |
| [Routed wires](evidence/short_rc.json) | 3 | 480 | None | 211.83 | Fail |
| [Routed with slower reset](evidence/repair.json) | 4 | 920 | 2,120 | 320.74 | Fail |
| [Routed with wider TX4 and `clk2`](evidence/heavy.json) | 6 | 960 | 2,130 | 325.19 | Pass |
| [Extra inverters on existing wires](evidence/assisted.json) | 6 | 720 | 2,030 | 299.26 | Fail |
| [Split fingers, fast ladder](evidence/split690.json) | 6 | 690 | 1,980 | 286.96 | Fail |
| [Split fingers, faster final stages](evidence/split710.json) | 6 | 710 | 2,000 | 290.20 | Fail |
| [Split fingers, revised ladder](evidence/split700.json) | 6 | 700 | 2,000 | 293.19 | Pass |
| [Same hardware, carry stress](evidence/carry700.json) | 6 | 700 | 2,000 | 293.04 | Fail |
| [Narrow final buffers](evidence/trim700.json) | 6 | 700 | 2,000 | 293.01 | Pass |
| [Narrow buffers, carry stress](evidence/trimcarry700.json) | 6 | 700 | 2,000 | 292.85 | Pass |

### Narrower final buffers restore reset

Each of the eight buffers feeding the last adders uses a 0.55 µm
evaluation NMOS on each rail in place of a 1.00 µm device. The
[paired comparison](evidence/common_trim700.json) verifies that only
those eight cells changed. This reduces the worst reset voltage on
the path from buffer 1202 to gate 1217 from 0.41583 V to 0.07857 V.

All 480 stored bits match at 1,980, 2,000 and 2,020 ps after their root
edges. The shared sampled Q band is 1,965.624–2,040.624 ps. The 2,000 ps
read leaves 34.376 ps before and 40.624 ps after the sample. At two
periods the bursts miss 118 and 94 bits. At three periods they miss
four and eight.

Each run passes 7,344 dual-rail driver checks, 12,816 logic-input
checks, 240 receiver-input checks and 6,192 timing-pin checks. The
weakest peak across these checks is 1.65007 V. The largest inter-pulse
reset voltage is 0.09590 V.

All 256 new transmitter pairs rise before any previous receiver input
in each of the ten adjacent launch comparisons. The half-supply lead
is 16.216–41.593 ps on the [original inputs](evidence/trim700_handoff.json)
and 11.495–39.932 ps on the [carry inputs](evidence/trimcarry700_handoff.json).
These are separate six-word runs with a new initialization between them.

### The original buffer misses reset at 700 ps

The split-finger TX4 with the original buffers passes the first burst.
The [receiver crossings](evidence/split700_handoff.json)
show every new transmitter output rising before the first old receiver
input. The lead ranges from 16.220 to 41.597 ps across five adjacent
launches. During the new partial product rises, 152–162 gates from the
preceding computation remain high and 30–34 have yet to rise.

The minimum transmitter setup and hold margins are 53.168 and 217.861 ps.
The weakest timing peak is 1.65007 V at `f907`. The worst logic-input
peak and reset are 1.66090 V and 0.09590 V. Each of the 7,344 driver
pulses and 12,816 gate-input events passes.

The [carry test](evidence/carry700.json) changes only the data sources.
It exposes incomplete reset on `n1202` and at the inputs of gates 1216 and
1217. Between repeated false pulses, the driver reaches only 0.41580 V
and the worst sink reaches 0.41583 V. The limit is 0.18 V.
The [read comparison](evidence/common700.json) still shows all 480
stored bits correct at 2,000 ±20 ps across the two bursts. The common
sampled Q band runs from 1,965.624 to 2,040.624 ps. A 2,030 ps read
passes both bursts, but its late guard misses one bit on the original
words. The failed reset rules out this buffer setting for those inputs.

### The 960 ps run uses uniform transmitter widths

The 960 ps setting accepts a new word every 0.96 ns, or 1.042 billion
tiles per second during this burst. Six launches cover five distinct
words and repeat the last one. All 7,344 dual-rail driver pulses,
12,816 gate-input events, 240 receiver-input events and 240 stored bits
match. Gate 378's true B input has the weakest peak (1.65861 V) and
highest reset voltage (0.10544 V). Both meet the 1.62 V peak and
0.18 V reset limits. The minimum setup and hold times at the transmitter
are 82.485 and 428.816 ps.

For the 960 ps run the common sampled Q band spans 1,975.605 to
2,284.666 ps after each root. Reading at 2,130 ps maximizes the smaller
margin on a 10 ps grid, leaving 154.395 ps before and 154.666 ps after
the read. All bits also pass 20 ps earlier and later. A read exactly two
periods after launch fails on nine bits. A three-period read fails on 118.

Each new word overlaps the previous computation. At 960 ps every local
launch crosses 10% at least 17.08 ps before the first old output reaches
half supply. By the time every new TX4 rail has crossed half supply, some
old outputs have already risen. During the full span of new partial
product rises, 19–35 older arithmetic gates remain high and 5–16 have
yet to rise. The final old output rises 84.232–160.082 ps after the
last new product. See `half_supply.tx` and `half_supply.products`.

The [receiver crossings](evidence/heavy_handoff.json) include the wire
from each final gate. At half supply, the last new TX4 output rises
237.721–266.197 ps after the first old receiver input and
196.595–272.340 ps before the last old receiver input.

### Failed controls

Both 480 ps runs use the same layout-derived cell models and launch
zero, all ones and a mixed word. With routed wires, 165 of 256 false
rails on the first launch and 189 true rails on the next launch miss
1.62 V. The receivers see only 54 of 120 expected half-supply rises.
Every changing input still has at least 45.17 ps hold and 83.24 ps setup
at the transmitter.

With slower reset at 920 ps, all 4,896 driver pulses cross half supply
with the correct polarity. All 160 Q reads match at 2,120 ps. The
common sampled band spans 1,975.604 to 2,265.604 ps. Reading at two
periods instead gives 21 bad bits. Rail `t249` peaks at only 1.579 V
on the fourth word and both loads miss 1.62 V. This failure rules out
the setting even though the observed sums are correct.

## Circuits and timing

The [compact route](../compact_route/README.md) uses the short-AND LEF.
The bench uses the pin-identical strong cell family throughout the logic.
The device netlists include extracted diffusion geometry and internal
capacitances. The [wire importer](../extracted/network.py) replaces the
estimated signal wires with OpenRCX resistors and capacitors while keeping
all explicit tree padding and each 6 fF Q load. Grounded coupling adds
each mutual capacitance in full at both terminals. Use `--coupled` to
connect the corresponding capacitor between the two physical nodes.

On `cut2_short`, 2,946 signal nets connect 8,924 cell pins and 106 external
ports. The default network contains 8,106 distributed resistors and 10,842
grounded capacitors. Power and ground are ideal. Input and clock source
energy, external registers, a clock generator and readout circuitry are
outside the simulation. Reported energy integrates the 1.8 V device supply
over the whole TT run at 25 °C, including initialization and drain.

The timing ladder drives local pulse shapers with successively delayed
clock edges. Widths in the table are NMOS widths in µm. The sequence
lists inverter pairs and repeats the last pair to the end. A wider
`clk2` changes the load on the launch shaper's stop signal.

| Setting | Ladder pairs | TX4 output | TX4 NAND PMOS |
| --- | --- | ---: | ---: |
| Default | 0.80, 0.80, 1.15 | 0.95 | 1.15 |
| `--repair` | 0.50, 0.50, 0.70, 0.80, 0.95 | 1.15 | 0.42 |
| `--heavy` | Same as repair with `clk2` at 1.30 | 1.20 | 0.42 |

Each of these TX4 layouts occupies 32 sites (80.0768 µm²).
[The generator](tx.py) checks that their metal shapes, pins and footprint
match the original LEF. It runs Magic DRC, repeats extraction after GDS
readback and compares the resulting devices and widths with the modified
schematic. The [cell evidence](evidence/transmitters.json) includes hashes
of the extracted and reference views. Individual cell and abstract route
checks leave whole-chip GDS verification and power distribution untested.

## Read the measurements

The [checker](measure.py) compares each data pair with the expected logical
value at its driver, every gate input and each receiver. It requires a
half-supply crossing on the correct rail, a 90% peak and both rails below
10% between consecutive events. It checks the 48 timing taps and 1,032
local launch and assist pins. Data rises must fall within half a period
of their corresponding local timing edges. The transmitter checks use
the actual 10% launch window and 10–90% data transitions. Reported
20–80% slews use only paired crossings.

`quality` summarizes complete pulse groups and counts unmatched groups.
`audit_at_2t` always uses a two-period read. The other `read_trials` reuse
the same trace, with simultaneous reads of all 40 Q pins. `common_q_bands_ps`
intersects sample ranges in which both samples bracketing a read are
at most 10% of VDD for zero or at least 90% for one. The bench tests
the midpoint of each range and fixed read delays. It rounds each midpoint
to the nearest 10 ps and repeats the read 20 ps earlier and later.
`guarded_read_ps` lists tested settings that pass at all three times
within one band. The bench also checks that Q changes follow the expected
receiver events. The top-level verdict requires at least one passing read
schedule and all electrical checks.
The reads observe the output voltages. A downstream sampling register
would also need to meet its own setup and hold requirements.

## Reproduce

From `wave-physical`, prepare the [ngspice models](../README.md#reproduce),
the [Magic tools](../layout/README.md) and the
[compact route](../compact_route/README.md). The commands use ngspice
45.2 with KLU, one simulation thread and a 5 ps maximum transient step.

```sh
python3 -B -m unittest discover -s surfing/compact_wire
python3 -B surfing/compact_wire/tx.py --width 1150 --reset 420
python3 -B surfing/compact_wire/tx.py --width 1200 --reset 420
python3 -B surfing/compact_wire/run.py nominal --nominal
python3 -B surfing/compact_wire/run.py short_rc
python3 -B surfing/compact_wire/run.py repair --repair --period 920 --count 4
python3 -B surfing/compact_wire/run.py heavy --heavy --period 960 --count 6
python3 -B surfing/compact_wire/handoff.py heavy
python3 -B surfing/compact_wire/tx.py --width 1150 --reset 1150
python3 -B surfing/compact_wire/run.py assisted --assisted --period 720 --count 6 --offset 100
```

Each simulation needs a fresh build name. The directory
`build/surfing/compact_wire/<name>/` contains the staged models, `run.sp`,
`run.log`, `trace.raw` and `results.json`. A failed circuit check exits 1
after writing the results. Add `--measure` with the same settings to recheck
a completed run. During a run, `run.py --prefix` reads complete rows only and
reports observed peaks in `prefix.json`. A later pulse can raise a peak.
An incomplete trace has no functional verdict.

The [handoff checker](handoff.py) compares passing routed runs to the
saved summary and raw sample hash. Each row records a crossing time in
ps and the responsible pin. Positive `tx_before_first_rx_ps` means all
new transmitter output pairs rose before any previous receiver input.

## Select output width by routed load

[The split-finger experiment](split.py) adds a second NMOS and PMOS
finger to each TX4 rail above 22 fF on the route. Each finger has a
1.20 µm NMOS and 2.40 µm PMOS. The NAND PMOS width is 0.95 µm.
The extra source shares the adjacent inverter's supply diffusion. At the
last output a local interconnect strip reaches the original contact.
This keeps the 32-site footprint, metal, pins and obstructions unchanged.
On `cut2_short`, 140 of 512 rails receive a second finger, spanning
49 of 64 TX4 instances. A bit in each mask selects one output in
`t0, f0, t1, f1, t2, f2, t3, f3` order from least to most significant.
The bench generates and checks each distinct mask once, then simulates
its own extracted model with the original signal wires.

```sh
python3 -B surfing/compact_wire/split.py split690 --generate
python3 -B surfing/compact_wire/split.py split710 --period 710 --ladder 55 55 70 80 95 115 130
python3 -B surfing/compact_wire/clock.py guard
python3 -B surfing/compact_wire/split.py split700 --period 700 --ladder 55 55 70 80 95 95 115 115 115 95 115
python3 -B surfing/compact_wire/handoff.py split700
python3 -B surfing/compact_wire/split.py carry700 --period 700 --ladder 55 55 70 80 95 95 115 115 115 95 115 --carry-read 2030
python3 -B surfing/compact_wire/common.py
```

These cases use six words and a 100 ps input offset. Ladder entries
specify inverter pairs in 10 nm units. The 690 ps case uses
`55 55 80 95 115`. The 710 ps case slows the middle stages and speeds
up the end of the ladder. Both produce correct arithmetic events and
stored words. At 690 ps, 22 timing pins miss 1.62 V, with a minimum of
1.58644 V on `f910`. At 710 ps, 30 timing pins miss 1.62 V, with a
minimum of 1.56874 V on `f1154`.

The [timing cut](clock.py) retains the timing inverters and shapers,
including the routed branches and first load cells for 71 selected
timing pins. It grounds those cells' data inputs and leaves unselected
leaf inverter outputs unloaded. The [700 ps check](evidence/clock_guard_700.json)
finds a minimum peak of 1.63131 V on `f906` over two pulses. The full
tile tests all timing pins under actual data activity.

For a carry stress run, add `--carry-read` with an existing design's
read delay in ps and choose a fresh build name. The first two words
still launch zeros and ones. The next four put 511, 512, 511 and 512
on row 0, column 1, toggling all ten output bits. A passing run requires
the named phase and both 20 ps guards even if another delay works better.

### Isolate the carry reset failure

Run `python3 -B surfing/compact_wire/reset.py` after `carry700` to
[replay the buffer inputs](reset.py). The cut contains the extracted
buffer at gate 1202, both output wire networks and both receiving
cells. Sampled voltages from the full run drive each external input.
The receiving cells have open outputs. The cut therefore omits changes
to upstream loading and downstream transitions.

The [width sweep](evidence/reset.json) changes only the two evaluation
NMOS devices in the buffer. Each layout passes Magic DRC and matches
the original LEF. At 1.00 µm the cut reproduces the 0.41583 V full-tile
reset failure within 3.21 mV. A 0.70 µm device still leaves 0.20549 V.
At 0.60 and 0.55 µm the worst reset voltages fall to 0.11631 and
0.05998 V. Narrower devices delay the next rising edge, giving the
previous pulse more time to fall.

### Retest the final buffers on the full tile

Run these commands after the width sweep to use the 0.55 µm model for
the eight buffers feeding the last adders. Both bursts reuse the 700 ps
ladder, the routed wires and the 2,000 ps read from the original tile.
The [common read checker](common.py) verifies that only those eight
instances change between matched circuits. It checks both bursts at
each shared read phase, including the 20 ps guards.

```sh
python3 -B surfing/compact_wire/split.py trim700 --trim --period 700 --ladder 55 55 70 80 95 95 115 115 115 95 115
python3 -B surfing/compact_wire/split.py trimcarry700 --trim --period 700 --ladder 55 55 70 80 95 95 115 115 115 95 115 --carry-read 2000
python3 -B surfing/compact_wire/handoff.py trim700
python3 -B surfing/compact_wire/handoff.py trimcarry700
python3 -B surfing/compact_wire/common.py --trim
```

## Price extra drive on selected outputs

`--assisted` uses the 1.15 µm output inverter and 1.15 µm NAND PMOS,
a 0.55, 0.55, 0.70, 0.80, 0.95 µm ladder and the saved signal wiring.
The 720 ps trial centers input changes 100 ps after each root edge.
It adds the parallel output devices described below without new routing.
The original 59,076.66 µm² of cells plus 1,010.97 µm² of added
inverter footprints gives 60,087.63 µm². This estimate excludes the
effect of pin access, internal connections and changed placement.

All 240 stored bits match at 2,030 ±20 ps, within the sampled band from
1,990.624 to 2,070.624 ps. But `t1194` stays high across the last two
identical words, so receiver 30 sees five pulses for six launches.
Rail `n1202` also misses reset at 0.18295 V, as do both of its loads.
The full electrical check rejects this case.

### Isolate the heaviest transmitter wires

[The cut tests](probe.py) retain the drivers, local clock paths and
first load cells on the paths to ANDs 363 and 378. These include
`n237` at 46.26 fF and `t249` at 54.66 fF. Other inputs of cut load cells
are grounded. Each [probe result](evidence/probes.json) covers two words,
zero then all ones. The arguments give NAND PMOS width in nm, the first
three ladder inverters' NMOS width in units of 10 nm, period in ps and
data offset in ps.

```sh
python3 -B surfing/compact_wire/tx.py --width 2300 --reset 1150
python3 -B surfing/compact_wire/probe.py 420 55 640 110
python3 -B surfing/compact_wire/probe.py 1150 55 720 100 --threshold 25
python3 -B surfing/compact_wire/probe.py 1150 50 760 100 --width 2300
```

At 640 ps, the original footprint with the slower NAND reset has
overlapping pulses. At 720 ps, an extra inverter on each TX rail above
25 fF restores all 18 driver pairs, four sink pairs and six timing pins
in this cut. The extra inverter uses 1.15 µm NMOS width through 40 fF
and 2.30 µm above it. This assumes a direct connection to the internal
NAND and adds no wiring for that connection. Applied across the tile,
the 96 small and four large inverters would occupy another 1,011 µm²
before rerouting. The 760 ps trial adds gate 387 and uses 40-site
transmitters with 2.30 µm outputs, but `t249` reaches only 1.591 V.
Both sizing experiments reuse the original wires, so neither establishes
a routed operating point for changed geometry.
