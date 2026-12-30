# Search for a single-rail dot near 1 ns

The [split-carry dot](BALANCED.md#separate-the-carry-terms-before-the-cut)
computes four unsigned 4-bit products and their 10-bit sum. The goal is
to launch a new word every 1,000 ps while keeping the area and energy
advantages of single rail. The [measured results](RESULTS.md) include
the read delay from launch, which can span several periods.

## Check the archives

From `wave-lab`, run `make single-rail-check` with Python 3.10+, NetworkX,
SciPy and the sibling `wave-physical`, `wave-array` and `wave-eda` checkouts.
To check the [P30 short-carry trial](evidence/near_ns/short1220e116.json)
on its own, run this command from `wave-physical`.

```sh
python3 -B -m surfing.single_rail.qualification --check short1220e116
```

Expect `nominal pass`, `stress pass` and `overall pass`. P30 passed all
68 launches at TT with a 1,220 ps interval. The 32 standard words,
12 directed words and two 12-word random bursts with seeds 46293
and 57441 used the same schedule and 2,925.799 ps read delay.

For a failure example, check `p1000e138` instead. All eight training
sums matched at 1 ns, but 30 internal D checks failed. The offline
command succeeds when the evidence agrees with the recorded failures.

Run the remaining commands from `wave-physical`. For fresh transients,
use [ngspice with KLU and the pinned models](../reference/README.md).
Keep each run in a fresh directory and run physical jobs sequentially.

```sh
mkdir -p build/surfing
w=$(mktemp -d "$PWD/build/surfing/near_ns.XXXXXXXX")
python3 -B -m surfing.single_rail.qualification --replay short1220e116 "$w/p30"
```

Replay restores the archived route and schedule, trains the read once
and checks the remaining bursts at that delay. Inspect the three
stress reports under `$w/p30/stress/`. Append `--measure-only` to
remeasure the saved samples. Replaying `p1000e138` in a fresh directory
returns status 1 for the training failure.

## Search for a cut

Set `SKY130HD` as in the [routing guide](../../route/README.md). Use
Yosys with ABC and OpenSTA (`sta`). These two runs use estimated wiring
and the P24 seed. The first scores just that mapping.

```sh
python3 -B -m surfing.single_rail.optimize "$w/seed" --rounds 0
python3 -B -m surfing.single_rail.optimize "$w/sweep" \
    --cuts 3 --rounds 2 --beam 2 --moves-per-parent 8
```

`--cuts` adds timing-based relay boundaries on the first seed. Each
round expands up to `--beam` parents and tries up to `--moves-per-parent`
edits on each. Edits include pin swaps, sizing, carry rewrites, branch
delays and pulse grouping. Repeat `--source DIR`
to start from other mapped dots. Use `--routed DIR` instead to rescore
an existing route with its extracted wiring.

Read `search.json` for the proved shortlist in `selected`, the tradeoffs
in `pareto` and the reasons for rejection. The [optimizer](optimize.py)
limits cell area to 2,321 µm² by default. It minimizes the excess over
`--target-ps` (default 1,000 ps) first, then charged load, area and period.
The optional `--energy-limit-ff` caps the mean charged capacitance per
training word.
This proxy counts pin and wire loads, pulse trees and the 6 fF output
loads over eight cyclic carry words. It omits glitches and internal
cell energy.

Each candidate's `schedule.json` records the [paired timing estimate](pulse_schedule.py).
The defaults reserve 30 ps on either side of evaluation, with a 155 ps
E pulse and a 110 ps FAST lead at the roots. Inspect each relay's
`slack_ps` to see whether data arrival, early change or reset limits
the period. `phases_ps` and `widths_ps` give the FAST starts and widths.
`eval_ps` gives the E starts. All offsets are relative to launch.

## Try alternative carry logic

Extract the split-carry route once. The [rapid mapper](rapid.py) uses
direct majority carries in five product groups, changes branch delays
and regroups the E leaves. `--lookahead` adds a grouped carry for the
high sum bits. `--short-carry` keeps the two-level high carry and speeds
up the first bank. Each command proves the arithmetic and writes a
fresh mapping.

```sh
mkdir "$w/p24"
tar -xJf surfing/single_rail/evidence/carry5.tar.xz -C "$w/p24"
python3 -B -m surfing.single_rail.rapid "$w/p24" "$w/rapid"
python3 -B -m surfing.single_rail.rapid "$w/p24" "$w/look" --lookahead
python3 -B -m surfing.single_rail.rapid "$w/p24" "$w/short" --short-carry
```

To compare these mappings and try mixed delay chains on P24, run

```sh
python3 -B -m surfing.single_rail.optimize "$w/compare" --rounds 0 \
    --source "$w/p24" --source "$w/rapid" --source "$w/look" --source "$w/short"
python3 -B -m surfing.single_rail.mixed_balance "$w/p24" "$w/padded"
```

## Route and refit

To inspect the extracted P24 layout and propose edits without starting
OpenROAD, run [closure](closure.py) with `--replay`.

```sh
python3 -B -m surfing.single_rail.closure "$w/feedback" "$w/p24" \
    --replay --area-limit 2321
```

For fresh routes, configure OpenROAD and add `--route-rounds 1 --route-budget 4`
to the sweep in a new directory. This routes the shortlist and tries
edits on the tightest paths. The budget counts failed routes. Check
`physical/closure.json` for the best audited layout, its proposed edits
and rejections. With a saved seed, `closure --reuse` routes only new
edits. Add `--wave-route` to prioritize critical nets during routing.
Use `--trace TRIAL` with `--reuse` or `--replay` to rank by projected
period using matching TT samples. Add `--proposal-file FILE` to a
one-round replay to reuse the edits in a previous closure report.

To route a carry variant directly, use its mapping directory.

```sh
python3 -B -m surfing.single_rail.route "$w/look" --util 0.47826086956521746 --threads 4
```

The [tuner](autotune.py) accepts a closure report or one routed dot.
It fits the eight training words by default. `--fit-all` also uses fresh
and challenge traces. The six holdout words and independent stress
inputs stay reserved for verification. Use `--period 1000` to require
that exact interval. By default the first fit adds 20 ps to the projected
minimum. `--optimize-width` and `--optimize-lead` adjust E duration and
FAST lead. `--verify-only --schedule FILE` tests a frozen schedule directly.

```sh
python3 -B -m surfing.single_rail.autotune "$w/feedback/closure.json" "$w/tune" \
    --optimize-width --optimize-lead --random 32 --seed 46293
```

To fit a newly routed carry variant, replace the closure report with
its directory and choose a fresh output directory.

With [CAE access](../../../wave-lab/README.md#run-vcs-on-cae), check
settled arithmetic on any routed dot. This bench compares 10,108 launches
against `dot4_pipe` and the Python reference with each relay treated as a
wire. Use the TT library in `SKY130HD` to prepare the gates.

```sh
../wave-lab/scripts/cae.sh wave-surfing-single-rail-dot "$w/p24"
```

## Read the evidence

Inspect `autotune.json` for attempted schedules and separate area,
energy, timing and stress verdicts. In `verified/results.json`, training
sets one read delay for the 12 fresh, six challenge and six holdout
words. Directed stress and optional random words use that same read.
The four standard bursts determine `verdict`. Check `stress_verdict`
and `overall_verdict` for the additional inputs. The tuner returns
status 1 if any required check or budget fails.

The [pulse checker](pulse_check.py) requires a 30 ps D guard, correct
relay values, reset and at least 20 ps of read margin on both sides.
For a rejection, inspect `errors` and `diagnostics` in the failing burst's
`results.json`. In the aggregate report, `d_limits` identifies the
tightest setup and hold pins and `d_failures` lists the misses. Launch
indices start at zero. A guard miss rejects a schedule even when every
sum matches.

The 2,321 µm² limit applies to `route.cell_area_um2` before fillers and taps.
The `parts` inventory includes logic, padding, relays and local clock
buffers. The core area in `route.core_area_um2` includes empty sites.
Compare `fresh.occupied_pj` on the same 12 words. It averages supply energy
over complete launch periods after the first read. The default
`--energy-limit-pj` is P15's 7.040587 pJ/dot. Use `--energy-limit-pj 6.461649`
to require P24's occupied energy or less.
Both measurements exclude input drivers, external pulse sources and
receiver storage.

The [source estimate](evidence/estimates/sources.json) separately counts
input, E and FAST charging over launches 3–11. It multiplies the charged
capacitance by supply voltage squared and varies the coupling load from
zero to twice the extracted value. The lab check recomputes this estimate.
To verify the pin capacitances against the TT library as well, run

```sh
python3 -B surfing/single_rail/evidence/estimates/sources.py \
    --tt "$SKY130HD/sky130_fd_sc_hd__tt_025C_1v80.lib"
```

## Check other corners

Extract the archived P30 route and screen its 1,220 ps schedule and
trained read with the TT, FF and SS libraries in `SKY130HD`.

```sh
mkdir "$w/short_route"
tar -xJf surfing/single_rail/evidence/near_ns/short.tar.xz -C "$w/short_route"
python3 -B -m surfing.single_rail.corners "$w/short_route" "$w/corners" \
    --trial surfing/single_rail/evidence/near_ns/short1220e116.json
```

In `static.json`, compare the fixed schedule's checks with per-corner
retiming and the common schedule. The default stress scales wire R and C
by 0.8, 1 and 1.2, with ±10 ps edge jitter and ±5% delay variation.
Relay delays use a TT probe scaled by clock-buffer delays. Add
`--transient tt ff ss` to run the same schedule and read on the
first four directed words at each transistor corner. The [saved corner
results](evidence/estimates/corners_p30.json) passed at TT and failed
at FF and SS. The transient command writes `transients.json` and
returns status 1 for those failures.

## Rebuild the tile

The [shared tile](TILE.md) routes four dots with common operands and pulse
roots. Recheck all 40 outputs together after changing the layout.

Extract the split-carry tile once. The default replay uses the 1,700 ps
schedule. Select the [1,550 ps trial](evidence/tile_split_1550.json)
with `--report` on the same route.

```sh
mkdir "$w/split"
tar -xJf surfing/single_rail/evidence/tile_split.tar.xz -C "$w/split"
python3 -B -m surfing.single_rail.tile_run "$w/split" "$w/split_run" --replay
python3 -B -m surfing.single_rail.tile_run "$w/split" "$w/split_1550" --replay \
    --report surfing/single_rail/evidence/tile_split_1550.json
```

Append `--measure-only` to check the same samples again. For settled
arithmetic with [CAE access](../../../wave-lab/README.md#run-vcs-on-cae),
run the VCS bench on that mapping. It compares 10,160 launches against
the registered tile with each relay treated as a wire. The ngspice run
above checks the pulse timing.

```sh
../wave-lab/scripts/cae.sh wave-surfing-single-rail "$w/split"
```

For a fresh layout, use the same dot archive to build a tile.

```sh
python3 -B -m surfing.single_rail.tile_map "$w/tile" \
    --archive surfing/single_rail/evidence/carry5.tar.xz
python3 -B -m surfing.single_rail.route "$w/tile" --util 0.46 --threads 4
python3 -B -m surfing.single_rail.tile_verify "$w/tile/route" "$w/proof"
python3 -B -m surfing.single_rail.tile_run "$w/tile" "$w/trial"
```

Given passing training on the tile, `tile_opt` can move first-bank E loads
between local branches. Its `optimization.json` projects the new period
from the original placement and samples. Route and prove the new mapping,
then fit and test it again.

```sh
python3 -B -m surfing.single_rail.tile_opt "$w/tile" "$w/trial/training" "$w/paired"
```
