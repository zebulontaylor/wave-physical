# Predict the routed dot from its placement

Use the placed pin coordinates to choose a receiver read delay, then test
that exact delay on the coupled ngspice transient. At TT 640 ps, the
original wire assumptions put the first usable read **175 ps early**.
Using the [placement estimate](../pre_rc/estimate.py) put it 5 ps late.
The same estimate missed four reset failures in the 560 ps stress test.

## Hold the circuit fixed

[The forecast](forecast.json) identifies the six packed inputs and every
deck in the three-period comparison. All use the
[same generated dot](../compact_route/README.md) with 32 TX2 launchers,
242 gates, ten receivers, a 30 ps input ramp centered at root +70 ps,
a 5 ps maximum timestep and the same timing drivers. The original
`tight720_seed` changes the driver of 163 of the 274 final assist pins,
including 26 of 32 launchers. [The comparison](compare.py) regenerates
the original wire assumptions on the final pin assignment instead.
It checks device models, input sources, loads, graph hashes and the
actual terminal order on the estimated and extracted networks.

The original circuit uses small fixed capacitors on data outputs and
a separate resistor and capacitor model for timing wires. It assigns
only 1,223.52 fF to the 754 connected wire nets. The extracted network
has 2,449.19 fF to ground plus 1,332.56 fF between nets, or 5,114.31 fF
if both ends of every coupling capacitor are grounded. The latter
number counts loading at both terminals. Switching directions determine
the actual effect of coupling. These totals exclude device capacitance,
intentional padding and the 6 fF load on each Q pin.

| [Wire class](loads.json) | Original (fF) | Geometry (fF) | Calibrated (fF) | Routed, coupling grounded (fF) |
| --- | ---: | ---: | ---: | ---: |
| Transmitter outputs | 128.00 | 612.84 | 825.10 | 825.95 |
| Logic outputs | 524.00 | 2233.59 | 2804.91 | 2934.42 |
| Timing leaves | 373.28 | 686.89 | 662.35 | 790.76 |
| All connected nets | 1223.52 | 4151.76 | 4844.34 | 5114.31 |

[The bridge](run.py) reads the graph, placement, pin shapes and cell
sources. `raw` uses nominal layer coefficients. `placed` uses coefficients
fit to wire RC on a different dot, `dot4_inset`. Neither deck uses
`dot4_tight` routing, extracted RC or transistor measurements. Each sink
gets its predicted series resistance. Half the estimated net capacitance
goes to the driver and half is divided equally among all sinks.
This approximation preserves total capacitance and each driver-to-sink
resistance. It omits resistor sharing, route detours and explicit
inter-net coupling. The reference uses the distributed, coupled SPEF.

## Compare the same launches

The [results](results.json) give sampled Q intervals in ps from each
launch root. Every Q pin must be below 10% or above 90% supply as
appropriate on all six launches. A guarded read requires the chosen
delay and both ±20 ps checks to pass. The checker repeats these three
reads on the coupled waveform, including transition counts and ordering.
The stored outputs have no physical sampling flop in these decks.

| Period (ps) | Original interval | Geometry interval | Calibrated interval | Coupled interval | Calibrated reads that also passed the coupled guard |
| ---: | ---: | ---: | ---: | ---: | ---: |
| [720](edges720.json) | 1677.5–1977.5 | 1812.5–2052.5 | 1857.5–2087.5 | 1852.5–2062.5 | 1970 |
| [640](edges640.json) | 1672.5–1892.5 | 1807.5–1967.5 | 1852.5–2007.5 | 1847.5–1982.5 | 1920, 1930 |
| [600](edges600.json) | 1672.5–1852.5 | 1802.5–1927.5 | 1852.5–1967.5 | 1842.5–1947.5 | 1910 |

The original predictions failed even the center read on the coupled
samples at all three periods. Geometry alone passed its proposed guards
at 720 and 640 ps. At 600 ps its 1840 ps read had one bad bit and
its 1860 ps read failed at the early guard.

The table gives mean absolute errors in ps at 640 ps. Crossings use
half supply. Every value compares the same terminal and launch. No
offset correction is applied. The original wire model ties data sinks
directly to their drivers. Missing or unordered pulses remove the
entire pair from the comparison and appear under `invalid_pairs`.

| Measurement | Observations | Original | Geometry | Calibrated |
| --- | ---: | ---: | ---: | ---: |
| Gate output rise | 1452 | 86.322 | 23.270 | 5.138 |
| Gate output low gap | 1210 | 12.596 | 7.830 | 5.695 |
| Timing input rise | 1644 | 60.288 | 21.308 | 5.328 |
| Conducting input and assist overlap | 1452 | 16.119 | 7.548 | 4.270 |
| Receiver input rise | 60 | 125.715 | 36.135 | 6.231 |
| Receiver input width | 60 | 37.795 | 14.062 | 5.570 |

Overlap is the time from the later of enable or assist rise to the
earlier of release or assist fall. A false AND can start on one low
input. A majority starts with its first two agreeing inputs. The metric
uses the first conducting branch through its first release. A negative
value means that the intervals missed each other.

## Test a faster launch

The [560 ps plan](stress_plan.json) fixes the estimated deck and a
separate sensitivity check. On each data pair, between the previous
fall and the next rise, measure the minimum of the larger rail
voltage. Both rails must get below 180 mV together. Across 12,750
corresponding gaps at 720, 640 and 600 ps, the largest underestimate
was 100.763 mV. Adding this to the predicted worst trough at 560 ps
gives 192.882 mV and raises a warning.

The [coupled transient](stress_results.json) confirms four failed gaps.
The worst reaches 335.765 mV at the A input of gate 212 before launch 3.
The estimate alone gave a 92.119 mV worst trough at a different input.
The allowance caught the risk here, but underestimated its magnitude.
Independently, the estimate rejected eight timing inputs for insufficient
peak voltage. The coupled test rejected 32. Its common Q band was
1842.5–1907.5 ps. The predicted 1890 ps read had all 60 bits correct,
but Q0 on launch 2 failed at 1910 ps. Read timing alone misses the
underlying pulse failures.

## Change the placement

The [second placement](../matched_place/plan.json) keeps the same
cell circuit. The [estimated decks](matched_plan.json) use its new pin
positions before routing. At [600 ps](matched600_results.json) the estimate predicted a passing
burst. Its proposed 1940 ps read and both guard points transferred to
the coupled waveform. The routed burst nevertheless failed eight
timing peaks, four driver resets and eight sink resets.

On pair 149 before launch 3 the predicted 136.979 ps gap became
102.402 ps. The trough rose from 44.349 to 321.244 mV. The largest
estimated trough across all pairs was about 44.5 mV, so even the
additional 100.763 mV would have missed the violation. The output
wire `n149` had 12.79 fF against 10.60 fF predicted. The timing wire
`p0_2_l5` had 29.17 fF against 18.23 fF predicted. Several paths
changed together, so the comparison does not isolate a single cause.

At [560 ps](matched560_results.json) the estimate caught one bad driver
gap and two bad sink gaps. The routed transient failed eight driver and
16 sink gaps, along with 45 timing peaks. The worst receiver of pair
149 only returned to 629.236 mV. Both predicted guarded reads at 1920
and 1940 ps still returned the expected values.

## Locate routing detours on the tile

The [four copies](loads.json) of local parity gate 140 on the TX2 tile
have identical pin geometry. Placement predicts 10.87 fF and 25.56 Ω
on each false rail. The [global routing guide](../pre_rc/guide.py) sees
two [detours](../compact_repairs/rails.svg). It puts four of the ten
heaviest routed data wires in its top ten, including the three heaviest.
The placement model's top ten has no overlap with the routed top ten.

| Rail | Guide (fF) | Routed (fF) | Guide max R (Ω) | Routed max R (Ω) | Last reset trough at TT 640 ps (mV) |
| --- | ---: | ---: | ---: | ---: | ---: |
| n332 | 26.13 | 36.20 | 89.79 | 85.66 | 147.422 |
| n574 | 26.13 | 31.64 | 89.79 | 87.73 | 221.765 |
| n816 | 9.94 | 13.85 | 14.40 | 19.67 | −0.131 |
| n1058 | 9.94 | 10.83 | 14.40 | 9.36 | 3.723 |

The heaviest wire, n332, still resets. Pair 574 has 207.559 ps between
half-supply pulses, versus 240.600 ps on pair 332. Its timing leaf
`p1_2_l5` carries 29.48 fF, well above both the 18.75 fF placement
estimate and the 17.27 fF guide estimate. Compare the input and
timing paths as well as the output wire when choosing repairs.

The [full TX2 comparison](tile_results.json) shows a false pass at
640 ps. Using the [unchanged placement model](tile_plan.json) in
ngspice put the final trough of pair 574 at 0.755 mV, with a gap of
233.653 ps. Even the worst estimated data trough on the tile was
only 12.74 mV. Adding the standalone 100.763 mV allowance misses
the coupled failure on the driver and both sinks. The guide values
above compare wire loads only. This SPICE run uses placement alone.

The estimated common Q interval was 1915.501–2002.5 ps. The coupled
interval was 1892.5–1967.5 ps. The proposed 1940 ps read and both
guards were correct across all 240 bits. At 1960 ps the center was
correct but the late guard missed two bits. Receiver-input rises had
12.656 ps mean absolute error and 35.323 ps maximum error.

## Reproduce the comparison

Run from `wave-physical`. The following checks use the archived
crossings and need no routing build or ngspice.

```sh
python3 -B -m unittest surfing.estimated_wire.test_estimated
python3 -B -m surfing.estimated_wire.compare
```

To regenerate transients, use the [SPICE setup](../README.md), the
[dot4_tight placement](../compact_route/README.md) and the reference
builds for [the coupled dot](../compact_rc/README.md). The manifest
checks the placed inputs and deck hashes before simulation. Choose
a fresh work directory. Existing run directories are never replaced.

```sh
work=/dev/shm/wavepipe_estimated
python3 -B -m surfing.estimated_wire.manifest
for mode in tiny raw placed; do
    for period in 720 640 600; do
        nice -n 15 python3 -B -m surfing.estimated_wire.run "$mode" "$period" --work "$work"
    done
done
python3 -B -m surfing.estimated_wire.compare --samples --work "$work"
nice -n 15 python3 -B -m surfing.estimated_wire.run placed 560 --work "$work"
python3 -B -m surfing.estimated_wire.reset --predict --work "$work"
nice -n 15 python3 -B -m surfing.estimated_wire.stress --coupled --work "$work"
python3 -B -m surfing.estimated_wire.holdout --work "$work"
```

The simulation commands print the physical verdict. A completed
negative control still returns zero. The comparison commands fail
on an unexpected result. Use `--save` on a comparison to replace its
evidence after remeasurement. With the `cut2_tx2` route and
`tile640_coupled` build available, use these commands for the tile.

```sh
python3 -B -m surfing.estimated_wire.loads
nice -n 15 python3 -B -m surfing.estimated_wire.run placed 640 \
    --trial build/surfing/compact_route/cut2_tx2 --work "$work/tile"
python3 -B -m surfing.estimated_wire.tile --work "$work"
```

For the placement comparison, set `matched` to the directory that
contains the `matched600_coupled` and `matched560_coupled` builds.
The preview and final placement have identical DEF and graph hashes.

```sh
for period in 600 560; do
    nice -n 15 python3 -B -m surfing.estimated_wire.run placed "$period" \
        --trial build/surfing/compact_route/dot4_matched --work "$work/matched"
done
python3 -B -m surfing.estimated_wire.holdout --work "$work" --matched "$matched"
```
