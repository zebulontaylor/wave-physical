# Compare registered FEC kernels

Use these controls to price one [syndrome chunk](../../../wave-array/surfing/fec/syndrome/)
or one [Forney power](../../../wave-array/surfing/fec/eval/products/).
Every lane accepts a word on every rising edge. A depth of *k* means that
launch *n* reaches the receiver on edge *n + k*. A one-cycle
`_wave` RTL top runs as an ordinary launch and capture pair here.

## Routed controls

Each period in the table passed 10,000 launches in CAE VCS with extracted
delays. The TT energy column uses Liberty internal and leakage power plus
SPEF switching estimates. [Transistor-level checks](../../surfing/matched_power/fec/)
can reject settings that pass these checks. In particular, the four-symbol
D2 layout missed a midpoint setup check at 1,130 ps in the transistor test.
Use the same circuit model and measurement interval on both sides of an
energy comparison.

| Function | Depth | Occupied µm² | TT ps | FF ps | SS ps | TT pJ per occupied result |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [4 symbols, α¹⁷](fec4d1.json) | 1 | 2,186 | 1,666 | 1,024 | 7,584 | 5.77 |
| [4 symbols, α¹⁷](fec4d2.json) | 2 | 2,793 | 1,130 | 728 | 4,846 | 8.19 |
| [8 symbols, α¹⁷](fec8d1.json) | 1 | 4,437 | 2,150 | 1,328 | 10,316 | 12.51 |
| [8 symbols, α¹⁷](fec8d2.json) | 2 | 5,343 | 1,680 | 1,038 | 7,610 | 15.13 |
| [Cube, decoder product](pow3d1.json) | 1 | 1,768 | 3,084 | — | 14,398 | 4.42 |
| [Cube, 77 midpoints](pow3d2.json) | 2 | 3,581 | 1,810 | — | 7,620 | 9.60 |
| [Cube, 45 midpoints](pow3d2a.json) | 2 | 2,780 | 2,066 | — | 9,356 | 7.76 |
| [Power 15, cube registered](pow15d2.json) | 2 | 3,859 | 2,912 | — | 13,378 | 10.60 |

A dash indicates an extrapolated negative delay on a connected FF-corner
timing arc. The archive records the instance, raw SDF hash and static
bounds under `excluded`. Clipping a delay could hide a hold problem.

Each record lists the routed bank widths, hashes, clock tree sizes,
per-corner limits, measured input margins, midpoint and receiver checks,
and OpenSTA estimates. The 130 µm square routing core leaves space around
each lane. The comparison counts occupied cells including clock buffers
and dummy loads. It excludes distribution between lanes and external drivers.

### Match useful rates

From `wave-physical`, run the following against the saved gate records and
the [surfing schedules](../../surfing/fec/summary.json).

```sh
python3 -B pareto/fec/frontier.py
python3 -B pareto/fec/frontier.py --json > build/fec-frontier.json
python3 -B -m unittest discover -s pareto/fec
```

At a target of one four-symbol result every 720 ps, two identical D2 lanes
occupy 5,586 µm². One D1 plus one D2 requires 4,979 µm² and has aggregate
capacity for one result every 673.31 ps. This mixed option assumes independent
rates, buffering and suitable distribution. The fractional lower bound
is 4,383.46 µm², computed as the smallest registered area-period product
divided by 720. At 8,146.56 µm² the target would need a period below
387.42 ps to improve throughput per area at TT.

The calculation prices the requested launch rate even for an estimated
or training-only target. Check `coupled` and `holdout_passed` before
interpreting a schedule as a measured routed result. For a backlogged
batch of *b* useful words, the first edge is time zero and the last
capture is at `(b - 1 + k) T`. The JSON enumerates equal-area lane
combinations and assigns words to the earliest available capture slots.
That bound allows multiple inputs and outputs on one edge. It excludes
queue delays, post-edge settling, startup and spacer clocks. A source
requiring *s* extra active clocks per batch can issue at most
`b / ((b + s) T)` useful words per unit time. The energy column only
covers steady traffic. Charging fill, drain or idle cycles requires
their measured supply energy.

### Clock and activity checks

[prepare.py](prepare.py) reruns OpenSTA on the same routed netlist and SPEF
at each corner. Inputs have a 48 ps 20–80% transition, corresponding to an
80 ps linear ramp. Each result drives 6 fF. Setup, hold and high and low
pulse checks include 20 ps of uncertainty. The smallest even period also
reserves `5 + ceil(t / 1000)` ps for an interval of *t* ps, applied once
to the full period and separately to each half. The bench drives word
*i + 1* half a period after the local clock of receiver zero on edge *i*.
Every input must retain positive setup and hold slack for the routed skew
and wire delay. Each corner has its own clock setting. The checks do not
model simultaneous on-chip variation.

[check.py](check.py) verifies the staged SDF and sources, word order, launch
clocks, midpoint ages and D apertures, receiver D transitions and Q values.
It rejects a trace that cannot distinguish adjacent launches. Cubing and
the fifteenth power each cover every 10-bit input. The syndrome sweeps use
the [benchmark word generator](../../../wave-array/surfing/fec/bench/run.py)
and a separate polynomial evaluation. Words 170 through 177 are the eight
[held-out operands](../../surfing/fec/) in order. Three repeated final
operands replace the following three test slots. These repeats count as
timing checks and earn no useful throughput.

[report.py](report.py) counts every observed gate pin transition including
glitches. It integrates the five root intervals beginning at held-out
launch 3 and ending before launch 8. Power 15 and four-cycle cube controls
use intervals 4 through 7 so all captures refer to this operand set.
Only compare matching intervals. Switching power is checked independently
per driver against transition count and net capacitance. Each interval
issues one new operand and captures one useful answer. The estimated
energy in pJ is the reported watts times the period in ps.

## Timing the full syndrome front end

The single-root experiments produce a 10-bit partial evaluation. The
following screens include all 30 roots and the running state across 68
eight-symbol chunks. Each result is 300 bits. The complete
[receiver architecture](../../../wave-lab/reports/fec/) also needs key
generation, error evaluation, storage and correction.

| Front end | Last input to result | FFs | Mapped µm² | TT setup ps | TT state path ps | FF setup ps | SS setup ps |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [One update per beat](mapped.json), fec_stream_d2 | 3 | 1,869 | 84,674 | 14,497 | 2,071.955 | 10,293 | 74,805 |
| [Two-beat groups](combined.json) | 6 | 3,774 | 139,588 | 1,695 | 1,341.876 | 1,092 | 7,623 |
| [Two-beat groups with replicated launches](balanced.json) | 6 | 5,265 | 188,353 | 1,342 | 1,290.067 | 869 | 5,747 |

The original control fanout violates electrical limits, so its timing
is diagnostic. The [grouped fold](../../../wave-array/surfing/fec/fold/)
lets the feedback operation span two clocks. With the original chunk
network, the launch-to-midpoint path still needs 1,694.552 ps at TT.
The [balanced network](../../../wave-array/surfing/fec/syndrome/balanced.py)
assigns three roots to each 80-bit launch bank and groups four parity
terms. The launch-to-midpoint requirement falls to 1,084.972 ps,
leaving a control path as the limit. [Isolated fold timings](fold.json)
separate two- and four-beat controllers from the partial evaluations.

Only the replicated version in this table fits the 1,505.882 ps TT
budget before routing. All designs use a TT mapping with the same gates
at FF and SS. The grouped designs include ABC sizing with a `buf_2`
driver and 6 fF load. [map.py](map.py) screens register-to-register paths
with 20 ps uncertainty, an ideal clock, 48 ps transitions, no wires and
6 fF per output. Primary input arrival times, especially the fanout to
replicated banks, require separate checks. These numbers do not establish
link rate or a routed area for the full engine.

## Reproduce the controls

Use the [mapping setup](../../README.md#map-and-time-the-designs) and
[route setup](../../route/README.md). From `wave-array`, generate the
four syndrome interfaces, balanced replacement, grouped accumulators and
original decoder product.

```sh
python3 -B surfing/fec/syndrome/generate.py --out build/fec/syndrome
python3 -B surfing/fec/syndrome/balanced.py --prove
python3 -B surfing/fec/fold/generate.py --out build/fec/fold
python3 -B surfing/fec/eval/products/generate.py --out build/fec/products
```

From `wave-physical`, run `python3 -B pareto/fec/map.py --check` to verify
the generated source hashes against the integrated records. To rebuild
those records and the alternative Forney circuits, run these commands.

```sh
python3 -B pareto/fec/map.py
python3 -B pareto/fec/map.py --fold
python3 -B pareto/fec/map.py --combined
python3 -B pareto/fec/map.py --balanced
python3 -B pareto/fec/products.py
python3 -B pareto/fec/drive.py
python3 -B pareto/fec/deep.py
```

[products.py](products.py) forms each output bit of the cube and fifth
power as an XOR of single input bits and pairwise products. The generator
evaluates each basis vector and each pair of basis vectors to identify the
coefficients. The tests evaluate both expansions for all 1,024 operands.
The fifteenth power is the fifth power of the registered cube. The
[group sweep](products.json) varies the number of terms contributing to
each intermediate parity. The [deeper screen](deep.json) first stores
the 55 distinct quadratic terms, then registers subsequent parity groups.
The drive plans identify the ten input flops in the original mapped
netlist by their D nets. The trial runner checks the mapped hash and
equivalence after replacing those flops with `dfxtp_4`.

For example, build the four-symbol pipeline in a fresh trial. Run physical
jobs one at a time. Pick an unused gate label for each CAE run.

```sh
python3 -B scripts/trial.py --name fec4d2 --top fec4_pipe \
  --rtl ../wave-array/build/fec/syndrome/fec4.sv --bits 40 10 35
python3 -B pareto/fec/prepare.py fec4d2 fec4d2_check
../wave-lab/scripts/cae.sh wave-fec-gate fec4d2_check
```

Use the directory printed after `Local results in` as the final argument
to `python3 -B pareto/fec/report.py fec4d2_check build/vcs/run.XXXXXXXX`.
The command verifies the returned logs, reruns power analysis and writes
`pareto/fec/fec4d2.json`. Build outputs under `build/trials`, `build/gate`
and `build/vcs` contain the detailed per-pin reports. The table lists
the trial arguments for the other gate records. Use
`../wave-array/build/fec/` for the `syndrome/` and `products/` paths
and `build/pareto/fec/` for the generated `core.sv` paths.

| Name | Top | RTL | `--bits` | Additional arguments |
| --- | --- | --- | --- | --- |
| fec4d1 | fec4_wave | syndrome/fec4.sv | 40 10 0 | `--wave-cycles 1` |
| fec8d1 | fec8_wave | syndrome/fec8.sv | 80 10 0 | `--wave-cycles 1` |
| fec8d2 | fec8_pipe | syndrome/fec8.sv | 80 10 47 | |
| pow3d1 | fec_pow3_wave | products/fec_pow3.sv | 10 10 0 | `--wave-cycles 1` |
| pow3d1a | fec_pow3_wave | pow3_g0/core.sv | 10 10 0 | `--wave-cycles 1` |
| pow3d2 | fec_pow3_pipe | pow3_g2/core.sv | 10 10 77 | |
| pow3d2a | fec_pow3_pipe | pow3_g4/core.sv | 10 10 45 | |
| pow3d2b | fec_pow3_pipe | pow3_g2/core.sv | 10 10 77 | `--plan pareto/fec/drive.json` |
| pow3d4 | fec_pow3_pipe | cube_23/core.sv | 10 10 164 | `--plan pareto/fec/drive4.json` |
| pow15d2 | fec_pow15_pipe | pow15_g1/core.sv | 10 10 10 | |
| pow15d4 | fec_pow15_pipe | pow15_g4/core.sv | 10 10 110 | |
