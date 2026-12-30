# Repair global guides with placement fixed

For crowded routes, [exchange occupied tracks](RIPUP.md) with
`--ripup` or `--ripup-batch`. These policies can move blocking nets
while enforcing the final capacity of each edge.

Use `--guides` on the first route or [`--guide-control PATH`](#reroute-both-rails-using-extracted-loads)
once you have measured a baseline. Both options in the [routing compiler](README.md)
use the placed pins and FastRoute's remaining track counts. They preserve
the circuit, cell poses, power network, port locations and pulse assignments.
The feedback option let the adder pass a 640 ps training burst. A separate
burst [still failed at 640 ps](#check-the-reset-limit-at-640-ps).

## Reproduce a matched comparison

First build the lowered inputs as described in the [compiler guide](README.md).
Use the OpenROAD environment and fresh output directories. From
`wave-physical`, run both placement comparisons in sequence.

```sh
set -e
lower=../wave-eda/build/surf_lower
out=build/surfing/compile_route
for top in small_hd_wave add8_wave
do
  python3 -B -m surfing.compile_route "$lower/$top.json" "$lower/$top.hex" "$out/$top"
  python3 -B -m surfing.compile_route "$lower/$top.json" "$lower/$top.hex" "$out/${top}_guides" --guides
  python3 -B -m surfing.compile_route "$lower/$top.json" "$lower/$top.hex" "$out/${top}_guides" --guides --check
  python3 -B -m surfing.compile_route.guide_report "$out/$top" "$out/${top}_guides"
  python3 -B -m surfing.compile_route "$lower/$top.json" "$lower/$top.hex" "$out/${top}_place" --optimize
  python3 -B -m surfing.compile_route "$lower/$top.json" "$lower/$top.hex" "$out/${top}_both" --optimize --guides
  python3 -B -m surfing.compile_route.guide_report "$out/${top}_place" "$out/${top}_both"
done
```

[The comparison](guide_report.py) requires identical circuit, macro,
floorplan, placement, routing reserve and original global guide files.
It checks the recorded extraction, SPEF terminals and sink paths for
both runs. It reports detailed wire length, extracted wire capacitance
and the largest path resistance for each net family. `wire_end_total_ff`
sums per-net loads. A coupling capacitor contributes at both endpoints.
This measure excludes cell input devices. `changed_without_guide_edit`
counts other nets whose extracted values changed when detailed routing
responded to the guide edits.

Read `screen.preferred` before selecting a candidate. The comparison
prefers the guided route when at least one measured cost falls and none
rise. It checks total length, total endpoint capacitance, the maximum
load difference between complementary rails, and each family's peak
capacitance and peak path resistance. Ties and tradeoffs retain the
control. This recommendation leaves both build directories intact.

For an offline check of the policies, run
`python3 -B -m unittest discover -s surfing/compile_route`.
The tests include a mirrored load, a shared four-terminal leaf,
lower-metal detours, a blocked grid and an import with a changed guide.

## Select and check replacements

[The policy](guides.py) finds complementary rails by transistor macro
port and direction. It recognizes timing leaves from the graph's
assist assignments and considers other internal timing nets as well.
It leaves external nets and guides below metal 2 unchanged. For each
physical pin, it preserves every metal-2 cell in the original guide
that intersects a legal access rectangle. It skips a net if any pin
has no resolved access.

The pass scans the guides once. It sorts candidates by excess grid
steps above the pin span, then by counts of full and nearly full edges.
The next tie breaker is estimated peak path resistance times wire
capacitance, with the excess capacitance over the complementary rail
added to the heavier side. The net name resolves exact ties. Each
search spans at most 16 occupied pin cells and a rectangle of at most
2,048 grid cells including a two-cell halo on each side. Only the
first 64 candidates enter the search. `repairs.json` lists the examined
nets, skipped counts and accepted edits.

For two or three pin cells, the [grid solver](../compact_repairs/guides.py)
tries a least-cost common meeting point. It also tries each sink as
the first branch of a tree grown from the driver. A net can reuse its
own tracks. A new edge needs at least one free track, and an accepted
edit immediately updates the remaining budget. No later net can spend
that track again.

A replacement must preserve or reduce step count, estimated capacitance,
largest sink resistance, absolute load difference from the other rail
and both counts of crowded edges. Shorter replacements may use at most
two extra vias. At equal length the replacement must add no vias and
either relieve congestion or lower peak resistance by at least 5%.
The estimates use the [inset guide model](../pre_rc/guide_inset.json)
and the [layer and via paths](../pre_rc/guide.py). This conservative
screen can reject even a long detour if a direct route would leave
too few spare tracks.

OpenROAD reads `repaired.guide` and writes `imported.guide`. The hook
checks the rectangle multiset for every net and replays the pass from
the original guides and captured capacity. The route still needs
detailed routing, extraction and the separate [electrical checks](../compile/check.py).
A predicted load improvement alone does not qualify a clock rate.

## Compare extracted routes

Each row compares the same placement before and after enabling
`--guides`. Rows labeled `--optimize` use the [placement search](OPTIMIZER.md)
for both runs. All eight detailed routes finished with zero reported
violations. All four pairs reduced the largest data path resistance.
Each also increased at least one peak load, so the extracted
cost comparison retains the control in every pair.

| Placement | Edits / nets | Wire length (µm) | Total endpoint load (fF) | Peak data / leaf resistance (Ω) | Peak data / leaf load (fF) |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Small HD](evidence/guides/small_hd_wave.json) | 9 / 177 | 3,285.69 → 3,285.35 | 498.82 → 502.29 | 28.39 / 34.00 → 25.08 / 28.80 | 7.46 / 15.87 → 7.42 / 16.12 |
| [Small HD `--optimize`](evidence/guides/small_hd_wave_place.json) | 9 / 177 | 3,368.09 → 3,356.88 | 524.23 → 523.32 | 47.49 / 31.30 → 46.85 / 32.81 | 12.01 / 16.28 → 12.08 / 13.37 |
| [8-bit adder](evidence/guides/add8_wave.json) | 16 / 410 | 8,464.82 → 8,516.08 | 1,461.80 → 1,474.68 | 76.93 / 45.75 → 65.25 / 41.64 | 15.57 / 29.82 → 18.08 / 31.77 |
| [8-bit adder `--optimize`](evidence/guides/add8_wave_place.json) | 16 / 410 | 8,350.86 → 8,311.36 | 1,426.91 → 1,416.91 | 70.26 / 38.44 → 59.18 / 38.83 | 16.87 / 25.15 → 19.66 / 25.24 |

The adder illustrates why the comparison checks all nets after routing.
With the default placement, the model predicted 9.05 fF less load on
the 16 edited nets. Their measured sum rose 1.94 fF, and 339 other nets
also changed. The heaviest data net, `n67`, kept its original guide.
Its coupling rose from 4.23 to 6.13 fF. With `--optimize`, total endpoint
load fell 10.00 fF, but coupling on the unedited `t67` rose from 6.59
to 11.61 fF. Each report records these nets under `peak_loads`.

## Reroute both rails using extracted loads

Use `--guide-control PATH` in a second run when a completed baseline
shows long detours. Choose the original route without guide edits,
pass its graph, vectors and placement options again, and use a fresh
output directory. The two repair options are mutually exclusive.
The feedback run takes a single attempt because placement changes
invalidate the measured control.

```sh
top=add8_wave
lower=../wave-eda/build/surf_lower
base=build/surfing/compile_route/$top
trial=${base}_feedback
python3 -B -m surfing.compile_route "$lower/$top.json" "$lower/$top.hex" "$trial" --guide-control "$base"
python3 -B -m surfing.compile_route "$lower/$top.json" "$lower/$top.hex" "$trial" --guide-control "$base" --check
python3 -B -m surfing.compile_route.guide_report "$base" "$trial"
```

The [feedback pass](feedback.py) verifies the original extraction
and stores per-net loads plus control hashes in `guide_control.json`.
Before changing a guide, it requires byte-identical placed DEF,
original global guide, routing reserve, circuit, placement and cell
views. Results from a different placement cannot supply the loads.

The pass considers paired data first, sorted by peak measured load
plus absolute rail mismatch. It skips routes with less than two grid
steps of excess over the pin span. It tries both rail orders with both
old routes' tracks available. As it reserves new edges, it checks that
the second rail can still route. If either rail cannot fit, the pass
leaves both unchanged.

Each edited rail must save at least two steps and 1 fF against both
the original guide estimate and the extracted load. The estimate must
preserve or reduce worst path resistance and may add at most two vias.
The proposed mismatch cannot exceed the larger of the original
measured mismatch and 2 fF. That allowance covers roughly two grid
steps at this pitch. The solver can fill an available track, which
makes the final detailed-route and neighbor checks important.
It tries a timing leaf only when no data pair qualifies.
It examines at most 32 groups and commits at most one group per
128 loaded nets, rounded up and capped at 12.

In the report, `impact` separates measured changes on edited nets
from indirect changes on all other nets. It also lists up to five
largest increases in load and in pair mismatch, including unaffected
guides. Check the whole extracted design at the original period,
data phase and read delay before adopting a revision.

### What changed in the adder

The [matched post-route run](evidence/guides/add8_feedback.json)
edited three guides out of 410. It cut the heaviest data load from
15.57 to 10.78 fF, the largest data path resistance from 76.93 to
27.91 Ω, and the worst pair mismatch from 4.64 to 4.29 fF. Detailed
wire length fell from 8,464.82 to 8,395.76 µm. Both routes finished
with zero router violations.

The three edited nets lost 11.84 fF in total. The other nets gained
16.50 fF, including 3.51 fF on `t46`. The peak assist-leaf load rose
from 29.82 to 30.28 fF. These increases keep the original route as the
conservative choice under `screen`. On the [same six held-out inputs](../compile/evidence/routed/add8_wave_tt_holdout.json)
at 720 ps and a fixed read of 1,653.75 ± 20 ps, the
[new wires](evidence/guides/add8_feedback_holdout.json) raised the
minimum half-supply gap between successive words at gate inputs from
108.527 to 124.340 ps. Energy fell from 38.9410 to 38.7186 pJ/launch.
The smaller of the two Q margins fell from 193.75 to 188.75 ps.

### Check the reset limit at 640 ps

On the [automatic training burst](../compile/evidence/automatic/add8_wave_tt/training_640_320_70.json),
the original route fails on rail pair 67 and its receiving input
at gate 90. The [revised route](evidence/guides/add8_feedback_640_training.json)
passes. The largest common residual at the A input of gate 90 falls
from 0.28998 to 0.01184 V across all five gaps. In the first gap,
the [sampled waveforms](evidence/guides/add8_training_recovery.json)
give 0.28998 V at 1,367.5 ps before the edit and 0.00703 V at
1,362.5 ps after it. The number of samples with both rails below
0.180 V rises from zero to 15. The largest residual anywhere on
the new circuit is 0.01636 V at gate 142. VDD energy falls from
37.3386 to 37.2696 pJ/launch.

**Reject 640 ps.** On the second six-word burst the
[original](evidence/guides/add8_control_640_holdout.json) and
[revised](evidence/guides/add8_feedback_640_holdout.json) layouts
both read all 54 output bits correctly at 1,592 ps. Both fail at
gate 151's B input. Its worst common residual rises from 0.43094
to 0.43528 V. The [matched samples](evidence/guides/add8_holdout_recovery.json)
show gate 90's residual falling from 0.29121 to 0.01122 V on that same
burst. The gate 151 problem remains even with the original failure fixed.

For each adjacent pair of pulses, [the recovery check](feedback_bursts.py)
selects raw samples strictly after the previous half-supply fall and
before the next half-supply rise. At each sample it takes the higher
voltage of the two rails. The lowest such value gives the joint residual
in that gap. The worst residual is the largest of those minima. The
whole-circuit check includes drivers, gate inputs and receiver inputs.
Energy includes startup and drain, divided by the number of launches.
The ideal input drivers draw from separate sources.

### Check additional inputs at 680 ps

Use the original automatic read of 1,615 ± 20 ps, a 340 ps clock high
time and input ramps centered 70 ps after the root. The first input set
replays the seed 2 burst that failed at 640 ps. Seed 4 uses six distinct
additional words. A third burst alternates sums of 255 and 256 over
16 consecutive launches. For each odd operand, its complement produces
no carries. Incrementing that complement by one generates a carry
through all eight bits. The three separate bursts pass all checks on
both routes. Each entry shows the original result followed by the
feedback result.

| Inputs | Gap (ps) | Worst residual (V) | Q margins before / after read (ps) | Energy (pJ/launch) |
| --- | ---: | ---: | ---: | ---: |
| Seed 2 [original](../compile/evidence/automatic/add8_wave_tt/holdout.json), [revised](evidence/guides/add8_feedback_680_holdout.json) | 99.890 → 115.411 | 0.05425 → 0.01071 | 196.5 / 192.5 → 202.5 / 187.5 | 38.0492 → 37.9362 |
| Seed 4 [original](evidence/guides/add8_control_seed4.json), [revised](evidence/guides/add8_feedback_seed4.json) | 102.188 → 116.859 | 0.05222 → 0.01162 | 196.5 / 192.5 → 202.5 / 187.5 | 38.0800 → 37.9797 |
| Carry [original](evidence/guides/add8_control_carry.json), [revised](evidence/guides/add8_feedback_carry.json) | 117.608 → 121.590 | 0.05272 → 0.01204 | 198.5 / 192.5 → 202.5 / 192.5 | 37.9588 → 37.8619 |

Gap measures the shortest interval at half supply between all gate
inputs falling and the first arrival of the next word at that gate.
Q margins measure time stable on each side of the read, before the
20 ps guard is subtracted. These are TT, 1.8 V, 25 °C simulations,
using the generated devices and explicit coupling at a 5 ps maximum
step. They exercise the pulse core with ideal sources and unregistered
readout. The original placement and launch period remain fixed.

### Reproduce the adder bursts

Use the `base`, `trial` and `lower` directories from the matched run.
From `wave-physical`, generate the original two automatic bursts using
seeds 1 and 2. Seed 4 gives the first additional six-word burst after
excluding overlap with both automatic bursts and the original example
vectors. Seed 7 gives the first 16-word carry sequence among seeds 5
through 7 with no word repeated from those five files.

```sh
q=$(mktemp -d)
graph="$lower/add8_wave.json"
(
  cd ../wave-eda
  python3 -B -m surfing.vectors build/surf_lower/add8_wave.json --out "$q/training.hex" --seed 1
  for seed in 2 4
  do
    python3 -B -m surfing.vectors build/surf_lower/add8_wave.json --out "$q/seed$seed.hex" \
      --seed "$seed" --holdout "$q/training.hex"
  done
)
python3 -B -m surfing.compile_route.feedback_bursts carry --seed 7 > "$q/carry.hex"
python3 -B -m surfing.compile "$graph" "$lower/add8_wave_holdout.hex" --route "$trial" \
  --period 720 --read 1653.75 --out "$q/revised_720"
```

The 640 ps training run exits with code 1 on the original wires.
Both 640 ps runs on seed 2 also exit with code 1. The helper below
checks expected failures and stops on unexpected outcomes. Exit code 2
signals an input or simulation error.

```sh
set -e
check_burst() {
  expected=$1
  shift
  actual=0
  nice -n 12 python3 -B -m surfing.compile "$graph" "$@" || actual=$?
  test "$actual" -eq "$expected"
}
for role in original revised
do
  if test "$role" = original
  then
    route=$base
    train_exit=1
  else
    route=$trial
    train_exit=0
  fi
  check_burst "$train_exit" "$q/training.hex" --route "$route" --period 640 --high-ps 320 \
    --out "$q/${role}_training"
  check_burst 1 "$q/seed2.hex" --route "$route" --period 640 --high-ps 320 --read 1592 \
    --out "$q/${role}_holdout"
  for burst in seed2 seed4 carry
  do
    check_burst 0 "$q/$burst.hex" --route "$route" --period 680 --high-ps 340 --read 1615 \
      --out "$q/${role}_$burst"
  done
done
python3 -B -m surfing.compile_route.feedback_bursts compare "$q/original_training" "$q/revised_training" \
  --pins t67 n67 --pins pin_xg90_at pin_xg90_af
python3 -B -m surfing.compile_route.feedback_bursts compare "$q/original_holdout" "$q/revised_holdout" \
  --pins t67 n67 --pins pin_xg90_at pin_xg90_af --pins t144 n144 --pins pin_xg151_bt pin_xg151_bf
```

## Replay previously reserved circuits

These follow-up trials use the completed [reserved-circuit layouts](../../../wave-lab/reports/surfing/scale/README.md#reserved-circuits).
Their baseline extractions inform the repair, so they are separate from
the original blind scores. Each comparison keeps the corresponding
input vectors and fixed read delay.

For the [conditional swap](evidence/guides/swap3_feedback.json),
no data pair had an eligible detour. Of four timing leaves searched,
none met the replacement criteria. The new detailed DEF and `rc.json`
match the originals byte for byte. Only the date changed in the SPEF.
The [640 ps replay](evidence/guides/swap3_feedback_holdout.json) has the
same deck and sample hashes as [the original](../../../wave-lab/reports/surfing/scale/evidence/swap3/holdout.json).
All 36 bits pass at 1,260 ± 20 ps.

The [subtractor](evidence/guides/delta5x3_feedback.json) had two
candidate rail pairs and four timing leaves. None qualified.
The routed DEF and extracted wire loads again matched, with only the
date differing in the SPEF. The [640 ps replay](evidence/guides/delta5x3_feedback_holdout.json)
reproduced [the original](../../../wave-lab/reports/surfing/scale/evidence/delta5x3/holdout.json)
deck and sample hashes. All 36 bits pass at 1,450 ± 20 ps.
The largest joint reset residual was 41.49 mV and the simulated supply
delivered 17.19 pJ per launch. Neither reserved circuit gained speed or
saved energy from this policy.

To repeat the comparison, first generate the baseline layouts in the
lab's `build/scale_routed` as in the linked instructions. Return to
`wave-physical` and use fresh trial paths.

```sh
for name in swap3 delta5x3
do
  original=../wave-lab/build/scale_routed/$name/trial
  graph="$original/logic/${name}_wave.json"
  trial=build/surfing/compile_route/${name}_wave_feedback
  python3 -B -m surfing.compile_route "$graph" "$original/training.hex" "$trial" \
    --optimize --guide-control "$original/layout"
  python3 -B -m surfing.compile_route.guide_report "$original/layout" "$trial"
  delay=$(python3 -B -c 'import json,sys; print(json.load(open(sys.argv[1]))["read_ps"])' \
    "$original/holdout/results.json")
  nice -n 12 python3 -B -m surfing.compile "$graph" "$original/holdout.hex" \
    --route "$trial" --period 640 --high-ps 320 --offset-ps 70 --read "$delay" --out "${trial}_tt"
done
```

## Replay larger global routes

The following offline cases use existing global guides and capacity
snapshots. The counts and capacitance changes refer to proposed edits.
The previously routed detailed wires belong to other policies.

| Original global route | Loaded nets | Examined | Data edits | Leaf edits | Steps saved | Predicted wire load saved (fF) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Folded dot](evidence/guides/dot4_folded.preview.json) | 754 | 64 | 9 | 7 | 53 | 51.11 |
| [Four folded dots](evidence/guides/cut2_folded.preview.json) | 2,946 | 64 | 3 | 2 | 18 | 17.96 |
| [Four Tight dots](evidence/guides/cut2_guide.preview.json) | 2,946 | 64 | 8 | 4 | 45 | 41.97 |

To reproduce a prediction, pass any saved directory containing
`placed.def`, `cells.lef`, `graph.json`, `capacity.tsv` and `route.guide`.
The command works on temporary copies.

```sh
python3 -B -m surfing.compile_route.guide_report build/surfing/compact_route/cut2_guide --forecast
```

## Registered pulse cores

Use `--guides` with [the registered router](../compile_io/route.py) to run
[the mixed-height pass](mixed_guides.py) between global and detailed routing.
It preserves shell routes and considers core data pairs, timing branches
and timing leaves. All terminals must have met2 access. A route that dips
below met2 can compete for a replacement on met2 through met5. It returns
no lower-metal capacity to the search.

The pass ranks groups with at least four grid steps of detour, then
breaks ties by peak estimated load plus rail imbalance. It searches at
most 32 groups and changes at most 12. Both rails compete for capacity
together. The ranking estimates wire load from grid length and checks the
largest resistance from the driver to any access point. For old routes
below met2 it uses met2 wire and via2 resistance proxies. Use SPEF to
check the actual change, including other nets that share the channel.
The registered router's `--check` verifies the saved capacity, repaired
guides and imported guides against the placement.
