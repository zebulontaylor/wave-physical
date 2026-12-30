# Choose a routed pulse circuit before testing fresh words

Start in `wave-physical` with the [routing environment](README.md)
and the [lab workflow](../../../wave-lab/examples/surf_block/README.md)
available. The search takes registered RTL, a region manifest and optional
training words. It asks the lab workflow to lower the RTL, prove the graph,
route the cells and measure training bursts with coupled parasitics.
Each candidate stops at training. The search accepts no holdout file.

```sh
q=build/surfing/compile_route
job="$q/automatic"
python3 -B -m surfing.compile_route.search run \
  --manifest ../wave-eda/frontend/small_hd.json --rtl ../wave-array/rtl/small_hd.sv \
  --seed 1 --routes 2 --route-seconds 1800 --out "$job"
```

On success, `search.json` has status `selected` and `winner_folder` names
a training directory relative to the job. Leave the compiler, tools and
inputs unchanged for the next step. It rechecks the graph, wiring and
selected training trace, then tests new words once at the frozen read.

```sh
winner=$(python3 -B -c 'import json,sys
s=json.load(open(sys.argv[1]))
if s["status"] != "selected":
    raise SystemExit("No qualified route")
print(s["winner_folder"])' "$job/search.json") &&
python3 -B ../wave-lab/scripts/surf_block.py --from-training "$job/$winner" \
  --out "${job}_holdout"
```

If you supplied `--train FILE` instead of a generator seed, pass
`--holdout OTHER_FILE` to `surf_block.py`. The two bursts must have
disjoint input words. A failed holdout ends that qualification.

## Limit work or reuse a route

* `--routes N` allows 1 to 4 trials, including retries. The default is
  two. The first uses baseline placement. The second uses the
  [RC optimizer](OPTIMIZER.md). For a third trial, [guide repair](GUIDES.md)
  starts with the better passing placement so far, defaulting to the
  baseline if both failed. A fourth trial tests the other placement
  with guide repair. `--first-pass` stops at the first eligible layout.
* A placement that does not fit or a [recoverable routing failure](EXECUTE.md)
  consumes one trial. The next trial retries that policy with 15% more
  of the original site budget and the next seed. Following policies keep
  those settings. A fully measured electrical rejection advances to a
  different policy. Invalid inputs, timeouts, tool errors and inconsistent
  audits stop the search.
* `--route-seconds` limits total solver time. Each OpenROAD process gets
  the smaller of the remaining whole seconds and `--timeout`. Both
  defaults are 1,800 seconds. Queueing, placement and SPICE have separate
  costs. `--lock-timeout` bounds queueing per trial. `--stagnation 8`
  can stop eight consecutive identical marker sets early. The default
  disables this heuristic because detailed routing can resume progress.
* `--periods`, `--duties` and `--offsets` narrow the training schedule.
  The units are ps, thousandths of a cycle and ps, respectively. Specifying
  duties or offsets also disables the default recovery schedule. The
  electrical and read checks remain the same.
* For existing routes, replace `--routes N` with `--reuse DIR` once per
  layout, up to four. Each layout must match the newly proved graph
  exactly. This repeats training with zero OpenROAD time. For example,
  after a successful first trial you can rerun its timing search alone.

```sh
python3 -B -m surfing.compile_route.search run \
  --manifest ../wave-eda/frontend/small_hd.json --rtl ../wave-array/rtl/small_hd.sv \
  --seed 1 --reuse "$job/01_base/layout" --out "${job}_replay"
```

The job records the complete command and spent solver seconds per trial.
For a failed run, read its `run.json` and the failing stage log.
`layout/placement_failure.json` identifies a packing failure.
`layout/execution.json` describes router failures. `selection.json`
lists rejected timings and reasons. `search.json` with status `failed`
or `running` cannot authorize a held-out test, even if an earlier trial
was eligible.

## Compare existing measurements

The offline `rank` command takes a lowered graph, training file and
one or more triples of label, route directory and training report.
It rechecks the physical circuit and reconstructs the coupled training
deck. It requires matching logic, models, library, routing tool version,
corner, integration step and words. It rejects fixed-read reports.
It does not launch OpenROAD or ngspice.

The commands below reproduce the comparison using local routes with the
same names and hashes as the [audits](evidence/routes). The four suffixes
are the baseline, `_place` for `--optimize`, `_guides` for `--guides`
and `_both` for both switches. Use the baseline lowered graphs in the
[route guide](README.md). The raw training reports come from
[the pulse compiler](../compile/evidence).

```sh
d=../wave-eda/build/surf_lower
q=build/surfing/compile_route
r=surfing/compile/evidence
for top in small_hd_wave add8_wave
do
  python3 -B -m surfing.compile_route.search rank "$d/$top.json" "$d/$top.hex" \
    --candidate base "$q/$top" "$r/routed/${top}_tt.json" \
    --candidate placement "$q/${top}_place" "$r/routed_place/${top}_tt.json" \
    --candidate guides "$q/${top}_guides" "$r/routed_guides/${top}_tt.json" \
    --candidate both "$q/${top}_both" "$r/routed_both/${top}_tt.json" \
    --out "$q/compare/$top.json"
  cmp "$q/compare/$top.json" "surfing/compile_route/evidence/selection/$top.json"
done
```

Without local DEFs and SPEFs, run the comparison and evidence checks
on the archived summaries with `python3 -B -m unittest surfing.compile_route.test_search`.

## How selection works

1. Exclude electrical failures. Prefer the shortest passing period.
2. Measure the smallest setup, hold, gate-input gap, overlap and guarded
   read reserve. Keep candidates within one integration step of the
   best minimum. The full search uses the verified quantized read
   reserve. Offline training reports use the sweep read and the
   20 ps observation guard.
3. Compare occupied row-grid area, routed length, total wire capacitance,
   the peak capacitance and resistance on both data and assist leaves,
   and the largest absolute rail-pair capacitance difference. Total
   wire capacitance counts each coupling capacitor once. Include burst
   energy per launch when all stop times match.
4. For each metric, subtract the smallest retained value and divide by
   the largest. An invariant column contributes zero. Choose the lowest
   worst penalty, breaking ties by smaller sum, larger data voltage
   headroom, then label. The [ranking code](ranking.py) saves every
   component of this comparison.

## Measured route comparison

All eight baseline-graph layouts passed the route audit and separate
[mask checks](../assembly/compiled). Each passed six coupled training
launches at TT, 720 ps with a 5 ps integration step. The energy includes
startup and drain. Data C and R are the worst routed data-net values.
The imbalance column is the worst rail-pair difference. Each row links
to its physical audit.

| Layout | Wire (µm) | Data C (fF) | Data R (Ω) | Imbalance (fF) | Time margin (ps) | pJ/launch | Worst penalty |
|---|---:|---:|---:|---:|---:|---:|---:|
| [Hamming baseline](evidence/routes/small_hd_wave.json) | 3285.69 | 7.46 | 28.39 | 2.68 | 74.51 | 12.083 | **0.248** |
| [Hamming placement](evidence/routes/small_hd_wave_place.json) | 3368.09 | 12.01 | 47.49 | 2.20 | 75.96 | 12.111 | 0.472 |
| [Hamming guides](evidence/routes/small_hd_wave_guides.json) | 3285.35 | 7.42 | 25.08 | 2.73 | 74.17 | 12.072 | 0.267 |
| [Hamming both](evidence/routes/small_hd_wave_both.json) | 3356.88 | 12.08 | 46.85 | 2.00 | 75.67 | 12.112 | 0.459 |
| [Adder baseline](evidence/routes/add8_wave.json) | 8464.82 | 15.57 | 76.93 | 4.64 | 79.78 | 38.651 | 0.231 |
| [Adder placement](evidence/routes/add8_wave_place.json) | 8350.86 | 16.87 | 70.26 | 11.74 | 81.49 | 38.774 | 0.613 |
| [Adder guides](evidence/routes/add8_wave_guides.json) | 8516.08 | 18.08 | 65.25 | 4.54 | 79.36 | 38.785 | **0.208** |
| [Adder both](evidence/routes/add8_wave_both.json) | 8311.36 | 19.66 | 59.18 | 11.09 | 79.53 | 38.861 | 0.558 |

The [Hamming decision](evidence/selection/small_hd_wave.json) keeps the
baseline even though the optimizer reduced its estimated cost. The
[adder decision](evidence/selection/add8_wave.json) accepts higher peak
capacitance for a better balance of resistance and rail mismatch. Adding
or removing candidates can change these penalties. A selected layout
still needs independent input and corner tests.

## Automatic mapping and a frozen read

The [automatic Hamming layout](evidence/search/route.json) has 82 cells
in two logic levels. Its [assembled masks](../assembly/compiled/small_hd_wave_search.json)
passed the physical checks. A single prescribed training point at TT,
720 ps, 50% duty and 70 ps input offset [failed](evidence/search/rejected_720.json).
All six words sampled correctly but output 7 had extra or incomplete
transitions at 90% of supply. The [decision](evidence/search/inhibit.json)
withheld a timing code.

Reusing that route with the default TT schedule selected 640 ps at the
same duty and offset. The [training ledger](evidence/search/selection.json)
and [ranking](evidence/search/ranking.json) record the accepted setting.
The [frozen plan](evidence/search/plan.json) specifies code 107, or 1,070 ps.
The workflow replayed the selected trace before trying six
[disjoint words](evidence/search/vectors.json) generated with seed 2.
The [fixed read](evidence/search/holdout_640.json) passed at a minimum
reserve of 180.5 ps. Integrated energy was 8.968 pJ per training launch
and 9.213 pJ per fresh launch. The [summary](evidence/search/summary.json)
reports no overlapping consecutive launches by either overlap measure
for this short design. These tests demonstrate correct reads at TT for
the two supplied bursts. They do not establish a monotonic timing range.

To repeat the default schedule on a fresh route, use the archived bursts.
For the rejected point, add `--periods 720 --duties 500 --offsets 70`
and use a separate output directory. A rejected run exits nonzero.

```sh
e=surfing/compile_route/evidence/search
job=build/surfing/compile_route/hd_training
python3 -B -m surfing.compile_route.search run \
  --manifest ../wave-eda/frontend/small_hd.json --rtl ../wave-array/rtl/small_hd.sv \
  --train "$e/training.hex" --routes 1 --out "$job" &&
python3 -B ../wave-lab/scripts/surf_block.py --from-training "$job/01_base" \
  --holdout "$e/holdout.hex" --out "${job}_holdout"
```

## Compare different graphs of the same RTL

The [lab exploration driver](../../../wave-lab/scripts/surf_explore.py)
deduplicates proved graphs and spends the requested trial budget on a
shortlist. It calls [the contender comparison](contenders.py) after
training. To inspect the same comparison independently, pass the
successful training directories in the original order.

```sh
python3 -B -m surfing.compile_route.contenders "$trial_a" "$trial_b"
```

The command prints JSON with a zero-based `winner`, the objective,
candidate measurements and reasons for excluding alternatives. Each
path must be a completed automatic training run. The comparison checks
the original RTL, manifest, proof, ordered pins, training file, circuit
models, corner, simulator step, timing limits and shared compiler files.
The graph, optimization, duplication and spreading choices may differ.
The route timeout can decrease as the overall solver budget is spent.
Each comparison uses one interface and one wiring mode. A registered
circuit must have a passing frozen capture trial. A routed circuit must
have its matching audited SPEF. A mismatch exits nonzero with
`winner: null` and a reason.

Selection uses the same period and margin rules as route search.
Registered trials supply measured launch and capture slack. All graphs
contribute cell area, legal row area and read latency. Extracted layouts
also contribute wire measurements. Identical metrics break ties in input
order. The held-out evaluation belongs to the selected graph alone.
