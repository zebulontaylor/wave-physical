# Shorten detours by exchanging occupied tracks

Choose one optional repair when a compiled core or registered layout has
a long global route. Both policies run after global routing and before
detailed routing. They preserve placement, the circuit, assist assignment
and pin access. The default route is unchanged.

- `--ripup` tries local exchanges with up to eight blocking nets per
  target. It uses the Python standard library.
- `--ripup-batch` negotiates paths for up to 96 nets together. It needs
  NumPy and SciPy with `scipy.optimize.milp`. The saved runs used SciPy
  1.15.3 and a single HiGHS thread. The solve has a 300-node bound and
  no time cutoff. A bounded incumbent still has to satisfy all track
  checks. Exact selections can change across solver versions.

Use the [compiler setup](README.md) and a fresh output directory. For
example, from `wave-physical`, stage inputs and check them without
starting the router.

```sh
d=../wave-eda/build/surf_lower
out=build/surfing/compile_route/add8_trial_batch
python3 -B -m surfing.compile_route "$d/add8_wave.json" "$d/add8_wave.hex" "$out" \
  --ripup-batch --inputs-only
python3 -B -m surfing.compile_route "$d/add8_wave.json" "$d/add8_wave.hex" "$out" \
  --ripup-batch --check
```

For a full run use a fresh directory and omit `--inputs-only`. The same
flags are available in [the registered router](../compile_io/route.py).
Use `--check` after completion to replay the selection, compare the
reimported rectangles and check extraction. The two policies are
mutually exclusive with [prior guide options](GUIDES.md).

## How a replacement qualifies

Both policies start with the original `route.guide` and `capacity.tsv`.
Each mutable route must have at most 16 distinct pin grid cells and
resolved met2 accesses on the generated macros. A met1 landing at the
same grid location can reach a met2 pin only when the cell intersects
its actual met2 rectangle. The policies preserve boundary and HD
standard-cell wires. They consider data rails, pulse taps, branches,
leaves, stretch logic and spine stages. No top or gate IDs enter
selection.

The grid records spare met2 through met5 preferred tracks. An occupied
met1 edge can trade owners, but its demand cannot rise. Each solver
rebuilds final demand from every modified tree, rejects negative spare
counts and checks that the driver reaches all reserved pin cells and
guide vertices. The check includes untouched neighbors' fixed demand.
The grid does not model detailed via spacing or guarantee that the router
will find legal access.

[Local search](ripup.py) considers 20 high-load candidates with at
least 25 fF of raw guide load and five excess grid steps. It proposes
alternate trees, reassigns displaced owners and rolls back infeasible
exchanges. It requires at least 2 fF raw total savings and a decrease
under the fitted estimate. It bounds family peaks and the worst
complementary-rail mismatch. Large saturated regions can defeat the
bounded local search.

[Batch search](ripup_batch.py) uses the same 25 fF trigger. Temporary
trees may compete for full edges for up to 40 rounds. Contested edges
grow more expensive. The integer program can pick at most one tree
per net or keep its original. It checks capacity, via growth, worst
pair mismatch, family peaks, total load and counts above 50 fF.
If the solution creates another crossing of that threshold, the solver
adds candidates from the most loaded 32 nets and chooses again.
`new_over_limit` in `repairs.json` identifies remaining migrations.
`optimal_in_pool` concerns only the generated candidates. The
`overflow_by_round` values describe temporary path generation. The
installed guides must have zero overflow.

## Saved comparisons

These are **offline predictions**, starting from the same original
global guides for every policy. The peak and counts cover data, taps,
branches, leaves, stretch and internal spine wires. Each entry gives
peak raw wire load in fF and count above 50 fF. The separate `+10%`
screen multiplies every wire estimate by 1.1 before counting.

| Snapshot | Original | Local | Batch | Batch +10% count |
| --- | ---: | ---: | ---: | ---: |
| [8-bit adder](evidence/ripup/add8_wave_guides.json) | 24.89 / 0 | 24.89 / 0 | 24.89 / 0 | 0 |
| [Folded dot](evidence/ripup/dot4_folded.json) | 44.33 / 0 | 28.60 / 0 | 30.26 / 0 | 0 |
| [Four folded dots](evidence/ripup/cut2_folded.json) | 45.43 / 0 | 29.86 / 0 | 29.86 / 0 | 0 |
| [Generated TX2 dot](evidence/ripup/tx2.json) | 45.66 / 0 | 36.40 / 0 | 32.12 / 0 | 0 |
| [Registered weak TX2](evidence/ripup/tx2weak.json) | 41.09 / 0 | 29.22 / 0 | 32.94 / 0 | 0 |
| [RV32 initial placement](evidence/ripup/rv32_guides.json) | 109.82 / 8 | 89.02 / 3 | 60.10 / 2 | 2 |
| [RV32 feedback placement](evidence/ripup/rv32_feedback.json) | 113.26 / 8 | 113.26 / 7 | 68.82 / 4 | 9 |

The adder stayed byte-identical below the trigger. On four dots the
local policy changes 34 nets, compared with 66 for the same peak under
batch search. Total estimated load drops from 17,612 fF to 17,424 and
17,240 fF respectively.

In the feedback placement, batch search shortens `n743` from 113.26
to 14.93 fF. Two previously lighter nets, `p2_7_l2` and `t559`, rise
to 53.04 and 52.42 fF. The offline `--wide` sensitivity check pools
96-, 64-, 112- and 32-net runs, reversing the 112-net order. It reduces
the peak to 65.87 fF, with two wires still above 50 fF, no new crossings
and seven above threshold with the 10% allowance. Both RV32 cases
still need physical changes to clear that limit.

## Compare guide estimates with extraction

The raw estimate counts each preferred-direction grid step once
using [layer coefficients](../pre_rc/guide.py) and a met2 proxy for
lower metals. The [fitted estimator](ripup_fit.py) adds wire-length,
via and fanout terms learned from 1,236 internal nets on three
independent layouts. The policies keep both screens because a fit can
underestimate long wires.

[Five earlier extractions](evidence/ripup/validation.json) compare the
guides actually imported on those runs with their own SPEFs. Across
8,733 internal nets, 21 exceeded 50 fF. Raw geometry missed six,
a 10% allowance missed three, and the fitted model missed nine.
The TX2 spread route measured 50.65 fF on `p0_1_l0` where the prior
imported guide predicted 38.92 fF. **Use detailed extraction and
electrical replay to decide a clock rate.** The measured wires
belong to the older layouts. The table covers new proposals.

## Replay without OpenROAD

Run from `wave-physical` with the solver version above. The saved
arithmetic inputs contain only geometry, graph, guides and spare
track counts. A different solver version can affect exact replay.

```sh
set -e
root=surfing/compile_route/evidence/ripup
tmp=$(mktemp -d)
tar -xJf "$root/controls.tar.xz" -C "$tmp"
for name in tx2 tx2weak add8_wave_guides dot4_folded cut2_folded
do
  python3 -B -m surfing.compile_route.ripup_bench "$tmp/$name" > "$tmp/$name.json"
  cmp "$tmp/$name.json" "$root/$name.json"
done
for name in rv32_guides rv32_feedback
do
  tar -xJf "surfing/compile_io/evidence/routes/$name.tar.xz" -C "$tmp"
done
python3 -B -m surfing.compile_route.ripup_bench "$tmp/rv32_guides" > "$tmp/rv32_guides.json"
python3 -B -m surfing.compile_route.ripup_bench "$tmp/rv32_feedback" --wide > "$tmp/rv32_feedback.json"
cmp "$tmp/rv32_guides.json" "$root/rv32_guides.json"
cmp "$tmp/rv32_feedback.json" "$root/rv32_feedback.json"
python3 -B -m unittest surfing.compile_route.test_ripup
```

To recompute the [coefficients](ripup_fit.json) and error table, use
the corresponding completed routing directories. The validation
command requires `imported.guide` and rejects calibration SPEFs.

```sh
python3 -B -m surfing.compile_route.ripup_fit \
  build/surfing/compile_route/small_hd_wave build/surfing/compile_route/add8_wave \
  build/surfing/compact_route/dot4_pack134_guide
python3 -B -m surfing.compile_route.ripup_validate \
  build/surfing/compile_io/rv32_guides build/surfing/compile_io/rv32_feedback \
  build/surfing/compile_io/rv32_increment build/surfing/compact_route/dot4_folded \
  build/surfing/compile_route/dot4_tx2_spread
```
