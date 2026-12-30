# Compare five combinational kernels on SKY130 HD

The [timing-directed dot](evidence/generic/probe/dot4.json) passed
32 generic launches and all 68 [P30 launches](evidence/near_ns/short1220e116.json)
at **1,560 ps**. That is 279 ps over the 1,281 ps target, which allows
5% above P30's 1,220 ps interval. Relative to P30, the repaired dot
took 27.869% longer between launches, used 0.489% less cell area and
drew 13.739% more energy on the same nine occupied fresh periods.

The [original generic dot](evidence/generic/dot4.json) passed 24
launches at 1,454 ps. Its P30 replay stopped after 44 correct sums
when a relay missed the data guard on the directed burst.

The [five RTL tops](../../../wave-array/surfing/kernels/README.md)
use unsigned arithmetic. Each compiler invocation starts from the
corresponding SystemVerilog file. The [benchmark driver](generic_bench.py)
uses one set of search settings for every top. It ranks by estimated
period squared times cell area times energy. A larger score ranks lower.

## Search estimates

The compiler tries one to three banks, three logic lowerings, up to
four rewrites and eight alternatives per cut or edit pass. It keeps
four candidates per beam, runs one round of edits and proves the best
three feasible mappings. The [cost model](generic_cost.py) averages
the static and sampled period estimates, rounding up to whole ps.
The activity model uses the 16 training and fresh words. These are
the first-ranked **pre-route estimates** for each kernel.

| Kernel | Mappings scored | Lowering | Banks | Period (ps) | Cell area (µm²) | Energy (pJ) |
| --- | ---: | --- | ---: | ---: | ---: | ---: |
| [dot4](evidence/generic/dot4.json) | 187 | CSA | 2 | 1,526 | 2,299.706 | 5.691808 |
| [mul8](evidence/generic/mul8.json) | 196 | CSA | 1 | 2,264 | 2,055.722 | 4.550801 |
| [add16](evidence/generic/add16.json) | 121 | ABC | 1 | 2,200 | 778.246 | 2.488746 |
| [popcount16](evidence/generic/popcount16.json) | 113 | CSA | 1 | 1,318 | 571.798 | 1.259517 |
| [sum8](evidence/generic/sum8.json) | 116 | CSA | 2 | 1,291 | 1,064.771 | 2.925630 |

The compiler sources changed during this experiment. The
[static repeats](evidence/generic/replay/reproducibility.json)
matched all 733 scored mappings and all 15 shortlisted netlists.
The [comparison against the routed search inputs](evidence/generic/replay/official_current.json)
and [later repeat](evidence/generic/replay/current_replay.json)
record source differences. The repeats compare the static search
and normalize ABC timestamps and elapsed times in proof files.
The [OpenSTA repeat](evidence/generic/replay/retime.json) matched
the schedules, cost estimates and rankings on all 20 routed SPEFs.
The transient results below come from the original runs.

## Routed TT results

All five first-ranked routes reached a fixed read. Each ran eight
training, eight fresh and eight holdout launches at the final timing.
The STA column gives the period from static path bounds. The
ranked period averages that estimate with the sampled period.

| Kernel | Relays per bank | Cell area (µm²) | Core area (µm²) | STA (ps) | Ranked period (ps) | Energy estimate (pJ) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| dot4 | 15 + 10 | 2,277.184 | 4,723.28 | 1,976 | 1,668 | 5.847997 |
| mul8 | 16 | 2,436.086 | 5,074.87 | 2,171 | 1,794 | 4.675446 |
| add16 | 17 | 819.536 | 1,981.90 | 2,754 | 2,018 | 2.503023 |
| popcount16 | 5 | 556.784 | 1,981.90 | 1,488 | 1,340 | 1.135591 |
| sum8 | 10 + 7 | 1,066.022 | 2,212.12 | 1,969 | 1,573 | 3.191052 |

The tested periods below come from ngspice. Only a passing row earns
a qualified period. Fresh energy is the VDD integral per fully
occupied launch period on that kernel's own fresh burst. The two
rejected rows retain the passing fresh measurements for diagnosis.

| Kernel | Tested period (ps) | Read (ps) | Fresh (pJ) | Minimum D margin (ps) | Minimum read margin (ps) | Generic verdict |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| dot4 | 1,454 | 3,100.632 | 6.952476 | 65.687 | 241.562 | Pass |
| mul8 | 1,435 | 2,608.283 | 5.497353 | 14.376 | 224.283 | Holdout failed |
| add16 | 1,198 | 1,458.904 | 2.302786 | 70.594 | 171.760 | Pass |
| popcount16 | 1,060 | 1,771.211 | 1.188363 | 54.223 | 143.001 | Pass |
| sum8 | 1,114 | 2,302.947 | 3.305666 | 5.012 | 142.469 | Holdout failed |

The two failing D margins use the first or last sampled point on
the expected rail. Both failures returned the correct outputs at
the trained read. All other timing checks passed at those settings.

## Settled arithmetic

Each top passed 10,000 launches in VCS on CAE with its RTL alone
and another 10,000 with the selected mapping and RTL checked together.
The [stimulus generator](../../../wave-array/surfing/generic/prepare.py)
tests both directions of each bit before the random stream with seed
`0x57a9e`. The mapped check treats the relays as wires. It includes
the multiplier and sum mappings that later failed transient holdout.

The [dot proof archive](evidence/generic/dot4-attempt_2.tar.xz)
contains the weighted compressor certificate, ABC equivalence log,
and an independent miter over the original and mapped BLIFs. The
miter matched every output on all 4,294,967,296 input assignments.
The proof covers settled logic. The timing checks use the transient
samples from the routed design.

## Dot product against P30

Both circuits compute four 4-bit products and return their full 10-bit
sum. P30 uses the [short carry layout](RESULTS.md#stress-and-the-1-ns-control).
The generic compiler ranked the [two-bank layout](evidence/generic/dot4-attempt_2.tar.xz)
first after four routes. Its 25 relays divide into 15 internal and 10
output relays. The route also uses 238 logic gates, 20 delay cells and
eight clock buffers.

| TT measurement | P30 | Original generic | Repaired with probes |
| --- | ---: | ---: | ---: |
| Launch period (ps) | 1,220 | 1,454 | 1,560 |
| Read after launch (ps) | 2,925.799 | 3,100.632 | 3,431.802 |
| Cell area (µm²) | 2,303.459 | 2,277.184 | 2,292.198 |
| Core area (µm²) | 4,723.28 | 4,723.28 | 4,723.28 |
| VDD energy per dot (pJ) | 6.367429 | 6.941082 | 7.242219 |
| P30 launches checked | 68 | 44 | 68 |
| P30 timing verdict | Pass | Directed D failure | Pass |

The energy comparison uses the same 12 fresh inputs and the same
nine occupied periods, launches 3–11 counting from zero. The integral
includes the FAST and E trees. Ideal pulse sources, input drivers
and the receiver sit outside the supply measurement. All three layouts
use coupled wires, 1.8 V, 25 °C, 30 ps input ramps, 40 ps root ramps,
6 fF per output and a maximum step of 5 ps.

### How the original schedule failed

The compiler started from the extracted estimate. It fitted timing
on training and fresh inputs, froze the read and then ran holdout once.
The [saved route and measurements](evidence/generic/dot4-attempt_2.tar.xz)
include all four timing attempts.

| Trial | Period (ps) | E width (ps) | First failing burst | Result |
| --- | ---: | ---: | --- | --- |
| Seed | 1,976 | 180 | Training | 105 pulse or reset window errors |
| Fit 1 | 1,287 | 143 | Training | Seven E crossing errors |
| Fit 2 | 1,327 | 153 | Fresh | Four D guard errors |
| Fit 3 | 1,454 | 153 | — | All 24 launches passed |

At fit 3, the generic bursts left at least 65.687 ps of data margin
and 241.562 ps of read margin. The P30 replay used those exact offsets
and the same read. It started with the 12 fresh words, then ran eight
training, six challenge, six holdout and 12 directed words. The generic
training set shared one word with P30, `ffff0000`. Generic fresh shared
`00000000` and `ffffffff`. Generic holdout shared none.

On directed launch 5, the sum changed from 511 to 512. The high bit's
relay `l1_271` first sampled D above 90% of supply at 11,278.936 ps
in the transient. Local E crossed 10% at 11,301.093 ps. The 22.157 ps
setup margin fell 7.843 ps short of the 30 ps guard. The output still
read 512. The driver stopped before the two random bursts.

## Holdout failures

The [8-bit multiplier](evidence/generic/mul8.json) passed training
and fresh at 1,435 ps, then failed holdout launch 6 on the
[one-bank layout](evidence/generic/mul8-attempt_3.tar.xz).
At `l0_102/D`, bit 6 stayed high through 12,338.500 ps. Local E
closed at 12,324.124 ps, leaving 14.376 ps of hold against the 30 ps
guard. All eight holdout products matched. The compiler stopped at
the frozen schedule and left the multiplier without a qualified period.

The [eight-lane sum](evidence/generic/sum8.json) missed setup at
launch 4 on `l0_80/D`. The first high sample arrived at 6,790.500 ps
and E opened at 6,795.512 ps. The 5.012 ps margin also missed the
30 ps guard. This relay sits in the first bank. All eight output
sums matched on holdout.

## Repairs at exactly 1,281 ps

The [repair pass](generic_repair.py) reads the first-ranked route's
training and fresh traces. It scores changes to the data paths and
the pulse trees using those traces and the estimated effect of new
loads. Its projected floor is the shortest estimated interval for
those inputs. Each selected edit gets one new route and a fresh
timing test at the requested period.

| Kernel | Parent floor (ps) | Best projected floor (ps) | Selected change |
| --- | ---: | ---: | --- |
| [dot4](evidence/generic/repair/dot4.json) | 1,338 | 1,232 | First bank E distribution |
| [mul8](evidence/generic/repair/mul8.json) | 1,348 | 1,172 | Data buffering and E distribution |
| [add16](evidence/generic/repair/add16.json) | 1,118 | — | No proposal |
| [popcount16](evidence/generic/repair/popcount16.json) | 994 | — | No proposal |
| [sum8](evidence/generic/repair/sum8.json) | 1,040 | — | No proposal |

The last three floors already fell below 1,281 ps on calibration.
For the sum, the holdout failure at 1,114 ps still stands. The
repair planner never reads that burst.

The [repaired dot](evidence/generic/repair/dot4.tar.xz) used
2,292.198 µm² and had a 2,048 ps static estimate. Its first 1,281 ps
trial missed six E checks. Widening E from 144 to 154 ps cleared
training, but fresh missed five D checks. The next projection
required 1,347 ps. The exact-target run stopped before holdout.
The separate VCS and exhaustive checks passed on the repaired logic.

The [repaired multiplier](evidence/generic/repair/mul8.tar.xz)
used 2,481.130 µm² and had a 2,146 ps static estimate. At 1,281 ps
the second fit passed training and fresh with a 2,539.854 ps read
and 5.544740 pJ per occupied fresh period. During holdout, D changed
before E closed at `l0_229` on launch 1 and `l0_102` on launch 6.
All eight products still matched. The multiplier did not qualify.

## Timing-directed probes

The [probe benchmark](generic_probe_bench.py) takes the highest-ranked
repair route when one exists and the first-ranked original route
otherwise. The choice is fixed before calibration. It requests 1,281 ps
and uses the larger of that interval and the guarded timing floor.
The requested interval limits how fast the probe can launch. A pass
at 1,281 ps leaves faster periods untested.

The [probe model](generic_probe.py) ranks 512 ordered input pairs by
the extra timing extremes and glitch sites they exercise. It selects
four disjoint pairs for a third calibration burst. The [tuner](generic_probe_tune.py)
fits the training, fresh and probe traces together. It trains the
read once on the new schedule and checks fresh, probe and eight
independent words at that delay. The independent seed comes from the
SPEF hash. Those words exclude the entire model pool and all three
original streams.

The floor below precedes the extra guard reserve. Each row reports
the 32-launch check of the fitted schedule. Fresh energy uses that
kernel's own eight fresh words. Each linked report gives the independent
seed, individual words and sample hashes.

| Kernel | Route | Floor (ps) | Tested (ps) | Read (ps) | Fresh (pJ) | Min D (ps) | Min read (ps) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [dot4](evidence/generic/probe/dot4.json) | Repaired | 1,500 | 1,560 | 3,431.802 | 7.290814 | 58.017 | 262.719 |
| [mul8](evidence/generic/probe/mul8.json) | Repaired | 1,548 | 1,608 | 2,902.100 | 5.756154 | 62.041 | 261.099 |
| [add16](evidence/generic/probe/add16.json) | Original | 1,994 | 2,054 | 2,513.406 | 2.765695 | 61.415 | 385.078 |
| [popcount16](evidence/generic/probe/popcount16.json) | Original | 1,038 | 1,281 | 1,943.712 | 1.242508 | 141.315 | 198.503 |
| [sum8](evidence/generic/probe/sum8.json) | Original | 1,136 | 1,281 | 2,547.926 | 3.354112 | 84.119 | 183.445 |

All five passed all 32 launches. The population count and lane sum
ran at the requested interval. The dot, multiplier and adder each
needed 60 ps above their projected floor to satisfy the extra guard.

The dot's independent seed was `8911746931358130646`. With 157 ps E
and the same fixed read, the dot passed all seven P30 bursts. The
lowest data margin was 33.864 ps on the directed burst, 3.864 ps
above the guard. The minimum read margin was 262.674 ps. The
[probe archive](evidence/generic/probe/dot4.tar.xz) contains the
selection, schedules, frozen read and all 68 comparison measurements.

### Replay the new inputs on P30

The [P30 transfer test](evidence/generic/probe/p30_probe.json)
used the original 1,220 ps period and 2,925.799 ps read on the dot's
eight probe words and eight independent words. All 16 passed. Each
burst checked 200 relay data windows and 80 output bits. The smallest
read margin was 166.799 ps in both bursts.

| Burst | Tightest D check | Launch | Margin (ps) | VDD energy (pJ/dot) |
| --- | --- | ---: | ---: | ---: |
| Probe | `l1_42/D` hold | 3 | 62.335 | 5.914782 |
| Independent | `l0_171/D` setup | 7 | 57.628 | 6.416356 |

These energy measurements average five occupied periods, launches 3–7.
The two streams use different input transitions from the 12-word
fresh comparison.

## Check the saved results

From `wave-physical` with the sibling checkouts, Python 3.10+ and
NetworkX, run

```sh
python3 -B -m surfing.single_rail.generic_evidence --check
python3 -B -m surfing.single_rail.p30_probe --check
```

The checker verifies the RTL and archive hashes, regenerates the
mapped netlist and checks the recorded equivalence results. It audits
the placement, pin connections and coupled SPEF, reconstructs expected
relay bits, checks the frozen schedule and recomputes energy from the
saved per-period integrals. A successful check reproduces both passes
and rejections. It needs no PDK, simulator or prior build directory.

Each tested route archive contains the proof inputs, route audit inputs,
timing plans and burst reports. For example, extract the routed dot into an empty
directory and inspect `comparison_directed_results.json` for the failing
pin. The raw transient and transistor models stay in the build directory.

```sh
w=$(mktemp -d)
tar -xJf surfing/single_rail/evidence/generic/dot4-attempt_2.tar.xz -C "$w"
python3 -m json.tool "$w/comparison_directed_results.json"
```

## Repeat the comparison

Use the [compiler setup](GENERIC.md) from `wave-physical`. Set
`w` to a fresh directory and run the five kernels with the default
search, up to four sequential routes and up to two calibrations per
kernel. The second calibration is available only if the first fails
before the read freezes.

```sh
w=$(mktemp -d)
python3 -B -m surfing.single_rail.generic_bench "$w/official" --routes 4 --qualify
```

The command writes `bench.json` and one `search.json` per top. It
returns a nonzero status if a kernel fails qualification or the dot
misses the P30 target. Keep the results and run the repair planner
for all five. Route the selected proposals once. In these runs the
planner selected dot4 and mul8. The final command starts the separate
probe campaign.

```sh
python3 -B -m surfing.single_rail.generic_repair_bench "$w/official" "$w/repair" --target-ps 1281
python3 -B -m surfing.single_rail.generic_repair_bench "$w/official" "$w/repair" \
    --target-ps 1281 --tops dot4 mul8 --resume --qualify
python3 -B -m surfing.single_rail.generic_probe_bench "$w" "$w/probe" --target-ps 1281
```

Publishing rebuilds decks from the routed circuits and staged model
pin lists, verifies input hashes and remeasures the native traces.
The [CAE launcher](../../../wave-lab/scripts/cae.sh) runs a separate
VCS comparison with relays treated as wires. Pass the resulting log
directories with `--vcs` to the first two publication commands to
bind each launch count to its RTL and mapped inputs. The probe
reports reference the same proof and routed SPEF by hash.

```sh
python3 -B -m surfing.single_rail.generic_evidence --publish "$w/official" --folder "$w/archive"
python3 -B -m surfing.single_rail.generic_evidence --publish-repair "$w/repair" --folder "$w/archive"
python3 -B -m surfing.single_rail.generic_evidence --publish-probe "$w/probe" --folder "$w/archive"
python3 -B -m surfing.single_rail.generic_evidence --check --folder "$w/archive"
```
