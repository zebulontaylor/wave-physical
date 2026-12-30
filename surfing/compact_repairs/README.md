# Shorten detours on compact data rails

The [original tile](../compact_route/cut2_tx2.json) and the
[repaired tile](cut2_guide.json) have identical cell positions and pin
assignments. The [comparison](comparison.json) covers all 2,946 loaded
nets and 6,228 sinks. Both runs finished with zero OpenROAD routing
violations. The original route cleared on pass 8. The new run still had
a met2 short between `t821` and `t833` on pass 9 and cleared on pass 10.

![Four reflected copies of the same false rail before and after guide repair](rails.svg)

The [placement model](../pre_rc/estimate.py) sees the same pin distances
in each quadrant. On the original route, `n332` and `n574` run out to the
edges of the tile. New guides shortened those two wires. The other two
copies also changed when detailed routing assigned tracks again. In
particular, `n1058` grew from 10.83 to 14.59 fF.

| Measured wire load | Original (fF) | Repaired (fF) |
| --- | ---: | ---: |
| Highest transmitter load | 32.30 | 18.84 |
| Highest internal data load | 36.20 | 20.50 |
| Largest absolute difference within a true/false pair | 25.74 | 11.56 |
| Clock input | 56.85 | 59.12 |

The new highest internal load belongs to `n331`, which rose from 10.27
to 20.50 fF with its original guide. Use the new SPEF for pulse replay,
including branches whose guides stayed the same.

At 640 ps the [original coupled replay](../compact_rc/evidence/tile640_witness.json)
never sampled both rails of pair 574 below 0.18 V during the last reset.
The minimum of the higher rail fell from 0.222 V to 0.019 V in the
[repaired replay](../compact_rc/evidence/guide640_witness.json), with
25 samples below the limit on both rails. The [six-launch run](../compact_rc/evidence/guide640_coupled.json)
passed at TT, 1.8 V and 25 °C. Its weakest assist, `f1034`, peaked at
1.631 V against a 1.620 V minimum.

## Choose shorter guides

The [guide router](guides.py) keeps the [replicated tile](../compact_route/README.md#route-four-local-dots-together)
in place and replaces long data routes between global and detailed routing.
It uses each connected pin's broadest LEF access patch, transformed by its
instance orientation. A rail qualifies if its original met2 guides cover those
pin centres and the route uses at least nine more grid edges than their
bounding-box half perimeter. The search handles two or three occupied pin
locations and skips guides clipped by the die edge.

The [Tcl hook](guides.tcl) snapshots FastRoute's per-layer capacity and usage,
including blocked tracks. The search runs from each terminal on met2 through
met5, along preferred directions, within two grid cells of the pin bounding
box. It joins the shortest paths at the vertex with the lowest sum of costs.
A layer change costs 5. A planar edge costs 10 plus the integer part of
8 divided by its free tracks, with 4 extra on met2 to leave room for pin
access. These are routing preferences. Detailed routing still chooses the
wires and vias and checks spacing and connectivity.

The search processes the largest detours first. A rail can reuse its own
tracks. Each accepted replacement saves at least four planar edges and
updates the remaining capacity for later rails. After import, the hook
compares every guide rectangle and net against the plan, allowing reordered
rectangles.

Nine data rails changed. Their guides used 84 planar grid edges in place
of 181. Nineteen edges used their last available track. The
[comparison script](compare.py) checks the combined demand against
the original capacity snapshot after reloading all guides.

The optional `--leaf-guides` pass considers timing leaves spanning at
least 22 planar edges. It keeps every original met2 tile intersecting
each pin's metal. Starting at the driver, the search tries each first
branch and then joins the closest remaining terminals. Each accepted
tree saves at least four edges, reduces the [guide estimate](../pre_rc/guide.py)
of capacitance and keeps maximum estimated sink resistance at or below
the original. This option was off for the measured comparison above.
In a mixed-height layout, both passes leave the HD interface and
guides that touch li1 or met1 alone.

## Screen a detour along the die edge

In the [matched dot](../matched_place/README.md), `n149` already takes
the shortest path on the global grid. The timing branch `p0_1_b1` feeding
`f102` goes out to the right edge, using 30 grid steps for a 14-step
span. Data rail `t190` uses 22 steps for a six-step span.

Use `--matched --edge-detours 16 --leaf-guides` on a new trial to target
these two routes. The edge option restricts the search to guides that
touch the die edge and exceed the pin span by at least the given number
of steps. It counts the partial width at the die edge as part of the
last grid cell and requires replacements to stay in the interior.
With both options, timing branches and leaves get first choice of tracks.
This is a candidate for routing. The matched dot has no saved track
capacity snapshot, so its original guide alone cannot prove that either
replacement fits.

## Reproduce the comparison

Start in `wave-physical` with the [routing environment](../../route/README.md)
and completed `dot4_tight` and `cut2_tx2` builds. Choose an unused name for
each new physical trial. The route uses the same shared lock as the tile.

```sh
python3 -B surfing/compact_repairs/route.py cut2_guide --source dot4_tight
python3 -B surfing/compact_repairs/compare.py \
  build/surfing/compact_route/cut2_tx2 build/surfing/compact_route/cut2_guide
python3 -B surfing/compact_repairs/rails.py \
  build/surfing/compact_route/cut2_tx2 build/surfing/compact_route/cut2_guide > build/rails.svg
python3 -B -m unittest discover -s surfing/compact_repairs
```

The run leaves the original FastRoute output in `route.guide`. Inspect
`capacity.tsv`, `repairs.json`, `repaired.guide` and `imported.guide` in
`build/surfing/compact_route/cut2_guide` for the proposed changes and the
guides passed to TritonRoute. The comparison requires byte-identical initial
guides, placement, circuit and LEF. It reruns the [tile audit](../compact_route/audit.py)
and checks each saved DRC pass against the log. Per-net lengths sum DEF path
centre lines, excluding via heights and area patches. The `GRT-0008` warning
concerns estimating parasitics from imported guides. Wire loads here come
from the detailed-route SPEF with coupling counted in full on both nets.
