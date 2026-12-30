# Choose FAST locations for a single-rail dot

Each circuit computes the unsigned sum of four 4-bit products. Compare
the [routed measurements](evidence/optimized.json) in the
[Surfing chart](../../../wave-lab/build/pareto.html#surfing). A dot uses one
wire per value and [pulsed relays](README.md#what-the-window-does) at the
selected cuts, including the ten output bits.

## Routed results

The table compares routed dots at TT through P16. The
[lean variants](#compare-the-lean-variants) below use the same inputs.
The chart projects four copies using the same launch interval.

| Dot | Period (ps) | Cells (µm²) | Core (µm²) | Gdots/s/mm² of core | Projected Gtiles/s/mm² | mW | pJ/dot |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [Weak](../compile_dot/fast/routed.json) | 820 | 10,483 | 21,959 | 55.54 | 29.08 | 61.28 | 50.25 |
| [Original single rail](evidence/results.json) | 2,460 | 2,939 | 5,991 | 67.86 | 34.58 | 4.81 | 11.83 |
| Balanced 2-bank | 2,000 | 3,089 | 6,350 | 78.74 | 40.46 | 5.56 | 11.13 |
| Compact 3-bank | 1,540 | 2,929 | 5,991 | 108.39 | 55.42 | 8.27 | 12.73 |
| Input feedback, 2-bank | 1,460 | 2,451 | 5,075 | 134.97 | 69.86 | 4.97 | 7.26 |
| Compact 5-bank | 1,390 | 4,328 | 8,848 | 81.30 | 41.56 | 15.54 | 21.60 |
| Fitted 2-bank | 1,425 | 2,451 | 5,075 | 138.28 | 71.58 | 5.04 | 7.18 |
| Lean 2-bank | 1,480 | 2,321 | 4,723 | 143.05 | 72.78 | 4.76 | 7.04 |
| Retimed 5-bank | 1,260 | 4,352 | 8,848 | 89.69 | 45.59 | 16.72 | 21.06 |

The [lean two-bank layout](evidence/lean2.tar.xz) is the reference for
the [matched comparison](../../../wave-lab/build/pareto.html#surfing/variants).
It has 238 ordinary gates, 16 internal FAST relays,
10 output relays, 16 delay cells and 12 clock buffers. Removing 13
delay cells from the fitted layout saved 6.9% of the core area. The
launch interval rose by 3.9%. Its tightest D margin was 31.467 ps,
only 1.467 ps above the guard. The fitted layout had 35.244 ps.

The [retimed five-bank layout](evidence/retime5.tar.xz) uses 123 FAST
relays, 60 delay cells and 46 clock buffers. It accepts a new input
every 1,260 ps and reads each result 4,662 ps after launch. Its tightest
D margin was 40.333 ps. The routed static estimates are 1,759 ps for
this layout and 2,249 ps for the lean layout.

Power and energy cover complete occupied periods of the same
[12-word comparison](../compile_dot/fast/fresh.hex). They include the
local phase trees. Weak also includes 32 transmitters and 10 storage
receivers. Two interleaved P15 copies would deliver one
dot every 740 ps and occupy 9,447 µm² of core at 9.51 mW, assuming
the measured activity per copy. This estimate excludes the interleaver
and its wiring.

## Compare the lean variants

Among the variants through P24, the
[split carry schedule](../../../wave-lab/build/pareto.html#surfing/P24)
has the shortest interval that meets both goals. The
[P30 comparison](RESULTS.md#routed-dot-at-tt) covers later trials.
P24's 1,270 ps interval is 210 ps shorter than [P15's](../../../wave-lab/build/pareto.html#surfing/P15)
and 450 ps longer than Weak's. On the same 12 fresh words, it cuts
occupied energy by 8.22% and raises core density by 16.54% and
projected tile density by 18.71%. Occupied power rises from 4.757
to 5.088 mW. The shorter interval reduces energy per dot.
[P23](../../../wave-lab/build/pareto.html#surfing/P23) uses the least
occupied energy in this table at 6.427692 pJ/dot.

| Marker | Period (ps) | Above 820 (ps) | Read (ps) | Occupied pJ/dot | Full burst pJ/dot | Core Gdots/s/mm² | Projected Gtiles/s/mm² |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| P15 · Lean | 1,480 | 660 | 3,238.690 | 7.040587 | 6.863883 | 143.052 | 72.779 |
| P17 · Trim | 1,472 | 652 | 3,213.548 | 6.938205 | 6.746505 | 143.830 | 73.811 |
| P18 · Majority | 1,470 | 650 | 3,205.898 | 6.865744 | 6.709241 | 144.025 | 74.561 |
| P19 · Lean, shorter pulses | 1,403 | 583 | 3,233.182 | 6.837278 | 6.654852 | 150.903 | 76.774 |
| P20 · Early carry | 1,420 | 600 | 3,146.640 | 6.890248 | 6.701234 | 149.097 | 76.307 |
| P21 · Staggered carry | 1,385 | 565 | 2,993.337 | 6.615509 | 6.417594 | 154.916 | 80.103 |
| P22 · Early carry, refitted | 1,360 | 540 | 3,101.640 | 6.809685 | 6.613448 | 155.674 | 79.673 |
| P23 · Parallel clocks | 1,350 | 530 | 3,056.336 | 6.427692 | 6.239033 | 156.828 | 81.322 |
| P24 · Split carry | 1,270 | 450 | 2,927.499 | 6.461649 | 6.249824 | 166.707 | 86.397 |

Occupied energy averages complete periods from the first launch after
the initial read through the end of the last launch period. For P15
this covers nine periods starting at launch 3, counting from zero.
Full burst energy divides the entire supply integral, including
fill and settling, by 12. The matched comparison uses occupied energy
and requires at most 7.040587 pJ/dot with both densities at or above
P15's values.

## Choose the objective

For a launch interval of `T` ps, one core delivers `1000 / T` Gdots/s.
The density in the inspector is `10⁹ / (T × core area)` in Gdots/s/mm²,
with core area in µm² including empty sites. The tile chart projects
four independent dots onto the same axes as a 2×2 tile. One launch
returns four dots. It uses `10⁹ / (4 × T × cell area)` Gtiles/s/mm²,
with cell area in µm² per dot. This is one quarter of the dot rate
per occupied cell area. To clear 40 on that axis, the product
of cell area and period must be less than 6,250,000 µm²·ps.

These projections omit external phase generation, input drivers, output
sampling, and wiring shared between the four copies. Each dot includes
its own routed FAST and evaluation trees. Weak has stored outputs.
The single-rail receiver must read inside the common output pulse window.
The [routed 2×2 tile](TILE.md#routed-results) connects four P15 dots
to shared operands and pulse roots. Its [measured schedule](evidence/tile.json)
launches every 1,850 ps and reads all 40 bits at 3,856.962 ps. The tile
delivers 58.22 Gtiles/s/mm² of cells and 26.80 Gtiles/s/mm² of core.
Its nine occupied periods average 30.555632 pJ/tile.

## Balance all sections

[The screen](screen.py) tries the requested numbers of banks and maximum
gate depths. The minimum cut charges once for each distinct net crossing
a boundary. Fanout within the receiving section is free. The
[wave optimizer](../../../wave-eda/balance/README.md) inserts delay cells
on short branches and recomputes the timing with the edited loads.
`--first-spread-ps` controls the primary-input section. The remaining
sections have separate evaluation and reset transitions from the
preceding bank. They use `--spread-ps`. The [timing-based cut](cut_search.py)
also accepts individual path budgets for two or three banks.

The [compact mapper](compact.py) keeps the shared XORs and alternating
carry polarity in [dot4compact.sv](../../../wave-array/rtl/dot4compact.sv).
It removes the external launch and capture registers. It checks the
four products against the original arithmetic, checks the compact
adder weights, then uses ABC to compare the emitted gates and collapsed
relay connections with the compact arithmetic. This reduces the static
data path from 433 gates to 238 before delay insertion.

Run from `wave-physical` with the [routing environment](../../route/README.md)
and the [single-rail prerequisites](README.md#reproduce-the-dot).
Use a separate build directory for each sweep.

```sh
w=$(mktemp -d)
python3 -B -m surfing.single_rail.screen "$w/original" --banks 2 --depth 14 \
    --first-spread-ps 1820 --spread-ps 1500
python3 -B -m surfing.single_rail.screen "$w/two" --compact --banks 2 --depth 9 \
    --first-spread-ps 1300 --spread-ps 850 1000
python3 -B -m surfing.single_rail.screen "$w/three" --compact --banks 3 --depth 5 \
    --first-spread-ps 790 --spread-ps 800
python3 -B -m surfing.single_rail.screen "$w/five" --compact --banks 5 --depth 3 \
    --first-spread-ps 460 --spread-ps 500
python3 -B -m surfing.single_rail.retime "$w/five/b5d3f460s500" "$w/retimed" \
    --advance g269 --pad g269/A
```

Each `screen.json` ranks the ideal-wire estimates and lists the period
versus core-density frontier. A bank that meets its spread budget can
use zero delay cells. A change to the cut or delay cells requires a new
layout, coupled SPEF and pulse simulation.

The [retiming pass](retime.py) moves the carry XOR `g269` one bank
earlier. This puts its output on a new FAST relay before the logic for
sum bit 8. The extra delay at `g269/A` holds the shorter branch until
the other input arrives. Retiming checks the depth and delay budgets,
then proves that the new cut preserves the arithmetic.

At 1,280 ps the input to `l3_269` changed too soon on comparison
words 1 and 9, indexed from zero. Reducing the interval between the
third and fourth evaluations from 896 to 846 ps moved the evaluation
away from that change. The 1,260 ps schedule also adjusted the other
phases and FAST widths. The [recorded schedules](evidence/optimized.json)
give the exact control values for replay.

## Train and replay

The [fitter](fit_banks.py) measures the common data window on the eight
carry words. It places the first evaluation between the latest arriving
input and the earliest interference from the next word. For each later
bank, it measures setup relative to the previous evaluation and hold
relative to the previous FAST fall. It chooses the evaluation spacing
and FAST fall together, leaving time to recharge before the next pulse.
The minimum it reports is an estimate from those eight words.

For example, route and test the three-bank circuit with these commands.
The 2,080 ps calibration burst can return status 1 because the estimated
reset deadlines extend into the next window. The fitter accepts a trace
with only that diagnostic if the internal and output values pass.
It checks the actual reset delays before generating the next schedule.

```sh
v="$w/three/b3d5f790s800"
python3 -B -m surfing.single_rail.route "$v" --util 0.47826086956521746 --threads 6
python3 -B -m surfing.single_rail "$v" "$w/cal" --train-only --period 2080 \
    --eval-width 190 --advance 78
python3 -B -m surfing.single_rail "$v" "$w/trial" --fit-banks "$w/cal/training" --period 1540
python3 -B -m surfing.single_rail.challenge "$v" "$w/trial"
```

The eight carry inputs set a single read time. Twelve comparison inputs
and six challenge inputs keep that read time and the full pulse schedule.
Each burst drives its first input one period before the first launch.
Every data pin must remain valid through evaluation plus a 30 ps guard
on each side. The checker counts pulses and checks the FAST lead,
output levels, reset and arithmetic. The TT transients use 1.8 V, 25 °C,
5 ps maximum steps, a 6 fF load on each output and coupled wire RC.
The resulting periods describe the tested bursts. They are below the
static estimates and do not establish arbitrary-input timing or PVT
closure.

To replay a named point without remapping, use its `archive` and exact
entry name from [optimized.json](evidence/optimized.json). The replay
checks the route hashes before using the saved phase offsets.

```sh
w=$(mktemp -d)
tar -xJf surfing/single_rail/evidence/compact3.tar.xz -C "$w"
python3 -B -m surfing.single_rail "$w" "$w/run" --replay 'Single rail · Balanced compact 3-bank'
python3 -B -m surfing.single_rail.challenge "$w" "$w/run"
```

## Use the routed input windows

The [compact two-bank layout](evidence/compact2.tar.xz) has 16 internal
relays and ten outputs. [Feedback](feedback.py) measures the earliest
safe evaluation and latest safe hold for each input to the first bank.
It budgets the fastest shift of each delay cell against hold and checks
the slowest shift against setup. On the carry burst, five branches needed
one more delay each at a 1,310 ps target. Those edits add 50.048 µm².
The [new layout](evidence/feedback2.tar.xz) has its own extraction.

```sh
w=$(mktemp -d)
mkdir "$w/two"
tar -xJf surfing/single_rail/evidence/compact2.tar.xz -C "$w/two"
python3 -B -m surfing.single_rail "$w/two" "$w/cal" --train-only --period 2100 \
    --eval-width 190 --advance 78
python3 -B -m surfing.single_rail.feedback "$w/two" "$w/cal/training" "$w/edited" --period 1310
python3 -B -m surfing.single_rail.route "$w/edited" --util 0.47826086956521746 --threads 6
```

To try less padding after the first bank, keep the same input cone
and rerun the last optimization with a 1,000 ps spread budget for the
second section. The first section must match the routed calibration
design. This change removes 13 delay cells.

```sh
python3 -B -m surfing.single_rail.screen "$w/less" --compact --banks 2 --depth 9 \
    --first-spread-ps 1300 --spread-ps 1000
python3 -B -m surfing.single_rail.feedback "$w/two" "$w/cal/training" "$w/lean" \
    --period 1310 --apply-to "$w/less/b2d9f1300s1000"
python3 -B -m surfing.single_rail.route "$w/lean" --util 0.47826086956521746 --threads 6
```

The [screening data](evidence/balanced_scan.json) lists pre-route estimates
and rejected padding targets. The [rejected routed trials](evidence/rejected.json)
keep the launch intervals, controls, errors and output words. Each trial
records the archive, netlist and SPEF hashes. For example, replay the
five-bank test at Weak's interval with the commands below. The last
command returns status 1. Its eight sums matched, but the internal
checks found 306 data-window violations, five pulse violations and five
relay-output violations.

```sh
w=$(mktemp -d)
tar -xJf surfing/single_rail/evidence/compact5.tar.xz -C "$w"
python3 -B -m surfing.single_rail "$w" "$w/run" --replay c5p820 --train-only
```

## Repair the pulse schedule

The 1,430 ps two-bank trial had the correct sums but missed the input
guard at `l0_125/D` on a challenge word. Delaying the next launch by
30 ps left the evaluations at 1,420 and 2,525 ps. At 1,400 ps the
five-bank circuit saw late data at `l2_37/D`. Moving the last three
evaluations and their FAST pulses 35 ps later let it run at 1,390 ps.
The [rejected trials](evidence/rejected.json) preserve the failed
schedules and their wire hashes.

For a new timing search, `--repair-banks TRIAL` combines the training,
comparison and available challenge traces from one route and schedule.
When D misses its guard, the fitter measures the interval at the expected
voltage around the middle of E. It rejects a missing interval, clock,
reset or output error. Replay still checks the entire E pulse and both
30 ps guards. A period estimate alone earns no chart point.

On the two-bank route the fitter used the failed 1,430 ps trial to
move E from 1,420 and 2,525 ps to 1,404 and 2,501 ps. This made more
room before the next input arrived. At 1,425 ps the smallest D margin
over all four bursts was 35.244 ps. To reproduce that search, generate
the original training and comparison traces, then run the challenge.
Its expected data-window failure returns status 1.

```sh
w=$(mktemp -d)
tar -xJf surfing/single_rail/evidence/feedback2.tar.xz -C "$w"
python3 -B -m surfing.single_rail "$w" "$w/miss" --replay trimp1430
python3 -B -m surfing.single_rail.challenge "$w" "$w/miss"
```

Fit the new phases on those three bursts. The fitter reserves the
holdout for validation.

```sh
python3 -B -m surfing.single_rail "$w" "$w/fitted" --repair-banks "$w/miss" --period 1425
python3 -B -m surfing.single_rail.challenge "$w" "$w/fitted"
python3 -B -m surfing.single_rail.challenge "$w" "$w/fitted" --holdout
```

Schedules that used the comparison data for tuning also run the disjoint
[six-word holdout](../compile_dot/dot4_wave_holdout.hex). This gives 32
launches including training, compared with 26 for the original balanced
and compact three-bank runs. For example, replay the input feedback result
with the recorded phases and read time.

```sh
w=$(mktemp -d)
tar -xJf surfing/single_rail/evidence/feedback2.tar.xz -C "$w"
python3 -B -m surfing.single_rail "$w" "$w/run" --replay 'Single rail · Balanced input feedback'
python3 -B -m surfing.single_rail.challenge "$w" "$w/run"
python3 -B -m surfing.single_rail.challenge "$w" "$w/run" --holdout
```

## Trim the lean layout

[The mapper](lean_pad.py) moves one delay from `l0_36/D` to
`l0_173/D`. On each of `l0_34/D` and `l0_265/D`, it replaces two
short delay buffers with one `dlygate4sd3_1`. Ten swaps of symmetric
inputs change the pin loads and wiring while preserving the logic.
ABC checks the new mapping. The rerouted dot uses 14 delay cells
instead of 16, saving 20.0192 µm² of cell area.

Rebuild the mapping and route from `wave-physical` with the
[single-rail prerequisites](README.md#reproduce-the-dot).

```sh
w=$(mktemp -d)
mkdir "$w/lean"
tar -xJf surfing/single_rail/evidence/lean2.tar.xz -C "$w/lean"
python3 -B -m surfing.single_rail.lean_pad "$w/lean" "$w/trim" \
    --remove l0_36/D --add l0_173/D --compress l0_34/D l0_265/D \
    --swap g236/AB g230/AB g196/B g229/AB g237/A g237/B g239/B g270/B g127/AB g176/AB
python3 -B -m surfing.single_rail.route "$w/trim" --util 0.47826086956521746 --threads 4
```

At 1,470 ps, all six challenge sums matched but `l0_237/D` had
25.192 ps of margin on word 1. The repair used the training, fresh
and challenge traces. It narrowed E from 190 to 180 ps, moved the
two E rises to 1,458 and 2,523 ps and set the FAST leads to 55 and
48 ps. At 1,472 ps the four bursts passed with a minimum D margin
of 31.753 ps against the 30 ps guard. The separate holdout passed
at the same read as the other bursts. The static estimate was 2,168 ps.

To replay the measured circuit, extract the original route into a
fresh directory. The named schedule checks the archived hashes.

```sh
w=$(mktemp -d)
tar -xJf surfing/single_rail/evidence/trim14.tar.xz -C "$w"
python3 -B -m surfing.single_rail "$w" "$w/run" --replay 'Single rail · Balanced trim 2-bank'
python3 -B -m surfing.single_rail.challenge "$w" "$w/run"
python3 -B -m surfing.single_rail.challenge "$w" "$w/run" --holdout
```

## Use direct majority carries

The [majority mapper](lean_taper.py) changes eight full adders that
each take three partial products. NAND gates invert the products so
a three-input majority gives the active-low carry directly. The
second XOR becomes an XNOR to preserve the sum. This removes the
shared XOR from the carry path and saves 40.0384 µm² of logic area.
The [P18 route](evidence/majority2.tar.xz) keeps 16 delay cells.
At 1,470 ps its smallest D margin was 31.515 ps. The static estimate
was 2,183 ps.

Rebuild P18 from the lean archive.

```sh
w=$(mktemp -d)
mkdir "$w/lean"
tar -xJf surfing/single_rail/evidence/lean2.tar.xz -C "$w/lean"
python3 -B -m surfing.single_rail.lean_taper "$w/lean" "$w/majority"
python3 -B -m surfing.single_rail.route "$w/majority" --util 0.47826086956521746 --threads 4
```

## Shorten the pulses on the original route

P19 uses the original `lean2.tar.xz` with E rises at 1,459 and
2,560 ps, a 130 ps width and a 55 ps FAST lead at both roots.
The FAST widths are 1,091 and 730 ps. The search used the P15
training, fresh and challenge bursts, reserving six holdout words.
All 32 launches passed. The tightest D margin was 35.102 ps on
the holdout and the minimum read margin was 233.181 ps.

The 130 ps root pulse falls below the automatic planner's 180 ps
floor. This setting has no static period estimate. The
[leaf measurements](evidence/optimized.json) cover every relay on every
launch. At half supply, the minimum E width was 141.446 ps and the
minimum FAST lead was 27.815 ps. For each E pulse, the peak is the
highest transient sample between the 10% crossings. The lowest peak
was 1.64745 V, only 27.45 mV above the 1.62 V threshold.

```sh
w=$(mktemp -d)
tar -xJf surfing/single_rail/evidence/lean2.tar.xz -C "$w"
python3 -B -m surfing.single_rail "$w" "$w/run" --replay 'Single rail · Balanced lean 2-bank · 1403 ps'
python3 -B -m surfing.single_rail.challenge "$w" "$w/run"
python3 -B -m surfing.single_rail.challenge "$w" "$w/run" --holdout
```

## Move the carry logic across the cut

The [P20 cut](lean_cut.py) exchanges equal-weight terms `n171` and
`n233` so `g236` can evaluate without waiting for `n233`. Moving
`g258`, `g259` and `g260` into the first bank leaves 15 internal
relays. The [routed result](evidence/cut3.tar.xz) has 2,307.2128 µm²
of cells and the same core area as P15.

P20 uses 145 ps E pulses and has a minimum D margin of 55.852 ps.
P22 refits the same route to 1,360 ps by advancing E to 1,401 and
2,459 ps and shortening FAST to 1,068 and 695 ps. The minimum D
margin is 46.868 ps. The 2,147 ps static estimate uses a separate
180 ps reference pulse. Rebuild this cut from the lean archive.

```sh
w=$(mktemp -d)
mkdir "$w/lean"
tar -xJf surfing/single_rail/evidence/lean2.tar.xz -C "$w/lean"
python3 -B -m surfing.single_rail.lean_cut "$w/lean" "$w/cut" \
    --advance 258 259 260 --exchange 171 233 \
    --swap g239/B1/B2 g270/B1/B2 g236/A/B \
    --remove l0_231/D l0_256/D l0_234/D --add l0_173/D l0_268/D l1_39/D
python3 -B -m surfing.single_rail.route "$w/cut" --util 0.47826086956521746 --threads 4
```

## Stagger the relay evaluations

The [combined cut](lean_combo.py) regroups three carry terms, shortens
the delay chains and uses seven clock buffers instead of twelve.
The first FAST root drives two parallel branches. A second E buffer
delays evaluation for seven first-bank relays and another delays the
last three output bits. The ideal phase sources drive these trees
directly. The supply measurement includes the buffers and excludes
the external sources.

The [staggered carry layout](evidence/staggeredCarry.tar.xz) also
separates the carries from the XORs for sum bits 4 and 5.
[`g174` uses AND and `g239` uses OR](lean_logic.py) on the same input
pairs. The carry gates ignore the cases where those terms differ from
the original XNOR and XOR. The 1,385 ps schedule uses 170 ps E pulses
and passed with a 34.096 ps minimum D margin.

Rebuild from the [intermediate route](evidence/join3.tar.xz).
The mapper checks its placement and wiring before changing the carries.

```sh
w=$(mktemp -d)
mkdir "$w/join3"
tar -xJf surfing/single_rail/evidence/join3.tar.xz -C "$w/join3"
python3 -B -m surfing.single_rail.lean_logic "$w/join3" "$w/staggered" --profile join
python3 -B -m surfing.single_rail.route "$w/staggered" --util 0.47826086956521746 --threads 4
```

## Split the first pulse trees

The [parallel layout](evidence/cut3direct.tar.xz) uses the P20 data
paths. The first FAST root drives two buffers in parallel. The first
E root drives three groups of five relays. An extra buffer delays E
for the three highest sum bits. This [clock edit](lean_leaf.py)
reduces the local buffer count from 12 to eight. The ideal sources
drive more gates directly, so the measured energy omits the cost
of driving that extra load.

P23 uses 140 ps E pulses. Its minimum D margin was 30.724 ps on the
holdout, 0.724 ps above the guard. The 2,212 ps static estimate uses
180 ps E pulses. Rebuild using the [early carry archive](evidence/cut3.tar.xz).

```sh
w=$(mktemp -d)
mkdir "$w/cut3"
tar -xJf surfing/single_rail/evidence/cut3.tar.xz -C "$w/cut3"
python3 -B -m surfing.single_rail.lean_leaf "$w/cut3" "$w/direct" \
    --early-e 173 237 169 233 125 --parallel-e 236 259 260 267 268 \
    --fast-a 34 35 36 37 125 169 233 173 --late1 41 42 43
python3 -B -m surfing.single_rail.route "$w/direct" --util 0.47826086956521746 --threads 4
```

Replay P23 with its saved phase offsets and fixed read.

```sh
w=$(mktemp -d)
tar -xJf surfing/single_rail/evidence/cut3direct.tar.xz -C "$w"
python3 -B -m surfing.single_rail "$w" "$w/run" --replay 'Single rail · Balanced parallel clocks'
python3 -B -m surfing.single_rail.challenge "$w" "$w/run"
python3 -B -m surfing.single_rail.challenge "$w" "$w/run" --holdout
```

## Separate the carry terms before the cut

The [split carry mapper](lean_carry.py) moves the bit 4 XOR and AND
before the first relay bank. The two crossing signals now tell the
second bank whether the pair propagates a carry or generates one.
The mapper also computes a dedicated generate term for `g237` and
uses a separate OR for `g239`. The [pulse edit](lean_split.py) gives
`l0_236` and the two highest output bits an extra E buffer. It also
adds delay at `l0_171/D` and shortens the chains at `l0_34/D`
and `l0_265/D`.

The first FAST and E roots each drive two buffers directly. The
measured supply includes those buffers and excludes the external
drivers that supply the added root load.

The [routed dot](evidence/carry5.tar.xz) uses 242 logic gates,
25 relays, 14 delay cells and eight clock buffers. It occupies
2,278.4352 µm² in the same 4,723.28 µm² core as P15.

```sh
w=$(mktemp -d)
mkdir "$w/cut2"
tar -xJf surfing/single_rail/evidence/cut2.tar.xz -C "$w/cut2"
python3 -B -m surfing.single_rail.lean_carry "$w/cut2" "$w/carry4" --generate --carry-or
python3 -B -m surfing.single_rail.lean_split "$w/carry4" "$w/carry5"
python3 -B -m surfing.single_rail.route "$w/carry5" --util 0.47826086956521746 --threads 4
```

The fitter used 26 words from a 1,330 ps trial to estimate a 1,229 ps
minimum. At 1,270 ps, the E pulses start at 1,474 and 2,333 ps and
last 155 ps. The first FAST pulse starts at 1,410 ps and lasts 956 ps.
The second starts at 2,248 ps and lasts 711 ps. The 155 ps E width
falls below the static planner's 180 ps floor.

All 32 words passed. The holdout set the tightest D margin at
32.161 ps, leaving 2.161 ps beyond the guard. The minimum read
margin was 174.499 ps. The lowest E peak reached 1.72306 V and the
shortest local FAST lead was 45.396 ps. A separate run of just the
six holdout words with a 2 ps maximum step passed at the same read
with a minimum D margin of 36.123 ps.

Replay the saved route to check all four bursts at the original 5 ps
maximum step.

```sh
w=$(mktemp -d)
tar -xJf surfing/single_rail/evidence/carry5.tar.xz -C "$w"
python3 -B -m surfing.single_rail "$w" "$w/run" --replay 'Single rail · Balanced split carry'
python3 -B -m surfing.single_rail.challenge "$w" "$w/run"
python3 -B -m surfing.single_rail.challenge "$w" "$w/run" --holdout
```

## Check the faster trials

The [rejected schedules](evidence/rejected.json) record the first
failing burst for each trial. Word indices start at zero.

- `lean820` used Weak's 820 ps interval on the lean route. Training
  found 82 D violations, 112 incomplete windows, 49 reset failures,
  46 pulse errors and 38 incorrect relay levels. It found no common
  read for the eight words.
- `lean1376e100` shortened E to 100 ps. Both roots reached 1.8 V,
  but even the highest of the 26 E inputs peaked at 1.203 V.
  Every leaf missed the 90% threshold of 1.62 V.
- `lean1456` passed training, fresh and challenge. All six holdout
  sums matched, but word 4 missed the guard at `l0_268/D`.
- `staggered1325` on P21 and `cut3direct1310` on P23 each returned
  all 32 sums correctly. Both missed the D guard at `l1_42/D` on
  holdout word 1.
- `threeBank1230` split the carry logic across three banks. All eight
  training sums matched, but 140 pulse and reset windows failed.
  The D guard failed at `l0_232/D` on word 6 and at `l1_238/D`
  on words 1 and 5.

Two more 820 ps controls also failed training. Both had no common
read. The [parallel layout](evidence/cut3direct.tar.xz) missed 58 D
checks, 12 pulse checks and six relay levels. The
[split carry layout](evidence/carry5.tar.xz) missed 60 D checks, six
pulse checks and four relay levels.

To replay the three 820 ps controls, run each command pair in order.
Each replay returns status 1. Inspect `training/results.json` in the
corresponding output directory.

```sh
w=$(mktemp -d)
mkdir "$w/lean" "$w/parallel" "$w/split"
tar -xJf surfing/single_rail/evidence/lean2.tar.xz -C "$w/lean"
python3 -B -m surfing.single_rail "$w/lean" "$w/lean820" --replay lean820 --train-only
tar -xJf surfing/single_rail/evidence/cut3direct.tar.xz -C "$w/parallel"
python3 -B -m surfing.single_rail "$w/parallel" "$w/cut3direct820" --replay cut3direct820 --train-only
tar -xJf surfing/single_rail/evidence/carry5.tar.xz -C "$w/split"
python3 -B -m surfing.single_rail "$w/split" "$w/carry5820" --replay carry5820 --train-only
```
