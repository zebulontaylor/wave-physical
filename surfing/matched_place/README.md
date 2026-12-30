# Place the dot against measured pulse timing

Use the passing [tight dot](../compact_route/README.md) to place the same
circuit again. The search moves 195 logic cells and 39 assist inverters.
All 415 cell masters, rail polarities, assist assignments, driver sizes,
padding capacitors, ports and floorplan dimensions stay the same. The
active cells have generated layouts. The 28 timing capacitors still use
estimated footprints and synthetic access shapes.

## What the search measures

At each of 534 logic inputs, take the median time from the local assist
to the active data rail over the six launches of the
[600 ps coupled burst](../compact_rc/evidence/tight600_coupled.json).
Subtract the median of that logic level. The saved [reference](reference.json)
records this signed residual in ps. For example, a negative residual means
that data arrived earlier than usual relative to the local assist.

For a trial move, let ΔC be the change in [predicted wire capacitance](../pre_rc/estimate.py)
in fF relative to the source placement. Add
`1.25 × (ΔC_true + ΔC_false) + 1.5 × (ΔC_source_assist − ΔC_sink_assist)`
to each residual. The weights in ps/fF are search heuristics. They allow
a common assist delay to cancel and assign 2.5 ps/fF to the mean data load.
The wire coefficients come from a different dot, `dot4_inset`.

[The annealer](search.cpp) penalizes squared residuals, unequal rail loads,
large branch and leaf loads, long data wires and crowded bins of 42 sites
by four rows. It gives extra weight to leaves with low peaks, to pair 187
with the highest inter-pulse voltage and to pair 140 from a weak tile path.
It rejects one-site gaps and keeps the original horizontal mirroring.
[The Python wrapper](place.py) checks row legality and parity pin access.
All placements use the same threshold and timing ladder during replay.

The [frozen prediction](plan.json) includes both the raw and calibrated
models. The [control without the phase penalty](ablation.json) uses the
same random seed. It is a placement estimate only.

| Calibrated estimate | Tight dot | Phase weight zero | Matched dot |
| --- | ---: | ---: | ---: |
| 95th percentile absolute residual (ps) | 62.97 | 67.41 | 60.81 |
| Largest absolute residual (ps) | 116.28 | 126.94 | 96.96 |
| Largest true/false load difference (fF) | 2.50 | 2.19 | 1.80 |
| 95th percentile data load (fF) | 9.55 | 9.91 | 10.00 |
| Largest assist leaf load (fF) | 25.35 | 21.72 | 19.76 |

## Reproduce the placement

From `wave-physical`, start with the existing `dot4_tight` build and the
archived reference. Use `g++` with C++17 and libstdc++ for the seeded
shuffle. The first command creates a fresh
`build/surfing/matched_place/dot4_matched` preview with DEF coordinates.
It has no candidate SPEF or routing guides. The test also checks the
reference samples when their raw file exists.

```sh
python3 -B -m surfing.matched_place.preview
python3 -B -m surfing.matched_place.estimate
python3 -B -m surfing.matched_place.ablation
python3 -B -m unittest surfing.matched_place.test_matched
```

With the [OpenROAD environment](../../route/README.md), run the following
once when `build/surfing/compact_route/dot4_matched` is unused. It creates a
separate route. The comparison checks every preview coordinate and the
cell, port and net assignments against the source and route.

```sh
python3 -B surfing/compact_route/matched.py dot4_matched
python3 -B -m surfing.matched_place.routed
```

## What the router changed

The [detailed route](routed.json) closed on pass 7 with the exact planned
coordinates. Area stayed at 13,207.67 µm² of cells in a 23,962.98 µm²
core. OpenROAD reported 27.560 mm of wire, up from 26.606 mm. The 95th
percentile assist leaf load fell from 30.53 to 26.77 fF, but the largest
rail imbalance rose from 4.35 to 23.82 fF.

| Matched net | Placed (fF) | Global guide (fF) | Extracted (fF) | Placed length (µm) | DEF length (µm) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `p0_1_b1` | 17.81 | 33.59 | 43.01 | 100.36 | 224.96 |
| `t190` | 10.40 | 24.13 | 33.73 | 47.48 | 173.85 |
| `n149` | 10.60 | 11.13 | 12.79 | 47.14 | 48.81 |
| `p0_2_l5` | 18.23 | 17.18 | 29.17 | 108.58 | 122.26 |
| `p0_2_l0` | 19.76 | 20.16 | 34.36 | 120.10 | 150.20 |

These are diagnostics selected after routing. The [guide estimate](../pre_rc/guide.py)
already showed detours on `t190` and on `p0_1_b1`, the parent of the weakest
assist leaf at 600 ps. It missed extra capacitance on
`p0_2_l5`, which supplies gate 149. The final DEF lengths sum planar
segments without via height. Extracted loads include all coupling incident
on the net. The SPICE replay retains each coupling capacitor once between
its two conductors.

The same distinction appears in the original dot. At the predicted fF/µm,
extra length on `n187` added 5.22 fF. The remaining error was −1.66 fF.
Extra length on the assist net `p0_2_l1` accounted for 2.95 fF of a 9.08 fF
miss. It coupled to 54 nets for a total of 19.88 fF. The remaining error
combines layer choice, proximity and other effects absent from the
length model. It does not measure coupling in isolation.

## Check the complete coupled bursts

The original placement failed at [560 ps](evidence/tight560_coupled.json)
and passed at [600 ps](../compact_rc/evidence/tight600_coupled.json) and
[640 ps](../compact_rc/evidence/tight640_coupled.json). The new placement passed at
640 ps and failed at 600 and 560 ps on the same six words. At 600 ps,
`f159` improved from 1.645 to 1.726 V and the largest voltage between
pulses at pair 187's sinks dropped from 101 to 25 mV. The worst assist
moved to `f102`. Eight assist pins missed the 1.62 V high threshold.
Four drivers and eight receiving inputs failed to return below 0.18 V.

| TT period | Placement | Verdict | Worst assist (V) | Highest reset (V) | Max assist skew (ps) | Common Q band (ps) |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| [560 ps](evidence/compare560.json) | Tight | Fail | 1.516 | 0.336 | 28.31 | 1842.5–1907.5 |
| 560 ps | Matched | Fail | 1.423 | 0.629 | 62.19 | 1842.5–1975.0 |
| [600 ps](evidence/compare600.json) | Tight | Pass | 1.645 | 0.101 | 27.45 | 1842.5–1947.5 |
| 600 ps | Matched | Fail | 1.608 | 0.321 | 61.74 | 1842.5–2012.5 |
| [640 ps](evidence/compare640.json) | Tight | Pass | 1.695 | 0.046 | 27.15 | 1847.5–1982.5 |
| 640 ps | Matched | Pass | 1.701 | 0.139 | 60.15 | 1847.5–2057.5 |

Skew spans the earliest to latest 50% assist rise in one logic level on
one launch, taking the maximum over levels and launches. The Q band
intersects valid sample times across every launch and output. Correct Q
reads alone miss pulse failures. At 600 ps the measured 95th percentile
absolute phase residual rose from 62.97 to 65.94 ps, despite the predicted
reduction to 60.81 ps. These directed bursts use TT devices at 1.8 V and
25 °C, six launches and a 5 ps maximum step.

### Why pair 149 missed reset

The direct `n149` route grew by only 4.25 µm and 0.91 fF. The same two
receiver instances still load each rail. In the full 600 ps simulation,
the assist fell 17.56 ps later on the third launch. The next two false
inputs reached half supply 22.54 ps earlier. That shortened the time
between those events from 231.61 to 191.51 ps. The 50% low interval on
`n149` shrank from 169.49 to 102.40 ps.

The [local replay](probe.py) keeps the majority driver, both receiving
gates and both distributed output wires. It drives the surrounding inputs
and receiver outputs from measured samples. Each row below swaps one set
of boundary conditions back to the original dot.

| Boundary restored | Voltage between third and fourth pulses (V) |
| --- | ---: |
| None | 0.384 |
| Six input rails | 0.118 |
| Local assist | 0.131 |
| Output wire network | 0.219 |

The [replay](evidence/probe.json) points to relative input and assist
timing as well as wire load. It overstates the full matched reset voltage
of 0.321 V by 63 mV. It uses the closest measured terminal by path
resistance for unobserved coupling nodes and grounds 1.77 fF with no
measured terminal on the matched network. Clamped receivers also remove
feedback through their outputs. Use the full burst for the pass or fail
decision.

### Replay one period

From `wave-physical`, use a fresh scratch directory. The first two Python
commands below run the matched and original bursts at 600 ps. The
matched run returns status 1 for its pulse failures and writes
`results.json`. The same commands work at 560 and 640 ps after changing
the period and directory names. The gate probe uses the two 600 ps traces.

```sh
scratch=$(mktemp -d)
routes=build/surfing/compact_route
python3 -B surfing/compact_rc/dot.py matched600_coupled --route "$routes/dot4_matched" --coupled --period 600 --scratch "$scratch"
python3 -B surfing/compact_rc/dot.py tight600_coupled --route "$routes/dot4_tight" --coupled --period 600 --scratch "$scratch"
python3 -B -m surfing.matched_place.burst 600 "$scratch/matched600_coupled" --control "$scratch/tight600_coupled"
python3 -B -m surfing.matched_place.probe "$scratch/matched600_coupled" "$scratch/probe" --control "$scratch/tight600_coupled"
```
