# How close does the single-rail dot get to 1 ns?

The [short carry dot](evidence/near_ns/short1220e116.json) passed
**68 launches at 1,220 ps** at TT. That includes 32 standard words,
12 directed stress words and two 12-word random bursts. The last
burst left just 2.582 ps beyond the 30 ps setup guard. The same
layout failed training at 1,160 and 1,000 ps.

The [reworked dot](evidence/near_ns/p1180e116.json) passed the standard
bursts at **1,180 ps** but missed three internal checks on each
stress burst. At **1,000 ps**, the [split-carry layout](evidence/carry5.tar.xz)
returned all eight expected training sums despite 30 internal data
violations. The [reproduction guide](OPTIMIZE.md#check-the-archives)
shows how to replay the saved schedules and inspect the failing pins.

## Routed dot at TT

Each launch computes four unsigned 4-bit products and returns their
10-bit sum. The [P15 and P24 baselines](BALANCED.md#compare-the-lean-variants)
each occupy 4,723.28 µm² of core including empty sites. P15 uses
2,320.976 µm² of cells. P24–P26 and P29 use 2,278.435 µm², including
25 relays, 14 delay cells and eight clock buffers. P27 and P28 use
2,267.174 µm² of cells in a 4,660.72 µm² core. P30 uses
2,303.459 µm² of cells in a 4,723.28 µm² core.

| Schedule | Period (ps) | Read (ps) | Gdots/s | Gdots/s/mm² of core | mW | pJ/dot |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [P15 · Lean](evidence/optimized.json) | 1,480 | 3,238.690 | 0.676 | 143.05 | 4.757 | 7.040587 |
| [P24 · Split carry](evidence/near_ns/p1270.json) | 1,270 | 2,927.499 | 0.787 | 166.71 | 5.088 | 6.461649 |
| [P25 · Shorter E](evidence/near_ns/p1230e138.json) | 1,230 | 2,899.481 | 0.813 | 172.13 | 5.226 | 6.428307 |
| [P26 · Longer hold](evidence/near_ns/p1258e140.json) | 1,258 | 2,899.492 | 0.795 | 168.30 | 5.112 | 6.431401 |
| [P27 · Reworked carry](evidence/near_ns/p1180e116.json) | 1,180 | 2,905.088 | 0.847 | 181.83 | 5.347 | 6.309445 |
| [P28 · Reworked carry, refit](evidence/near_ns/rapid_repair.json) | 1,260 | 2,984.549 | 0.794 | 170.29 | 5.059 | 6.373803 |
| [P29 · Split carry, refit](evidence/near_ns/p1360e140.json) | 1,360 | 3,002.550 | 0.735 | 155.67 | 4.731 | 6.434407 |
| [P30 · Short carry](evidence/near_ns/short1220e116.json) | 1,220 | 2,925.799 | 0.820 | 173.54 | 5.219 | 6.367429 |

Each row uses nine occupied periods of the same
[12 fresh words](../compile_dot/fast/fresh.hex). The VDD integral starts at launch 3
and ends one period after launch 11, counting from zero. It includes the
local FAST and E trees and excludes the ideal sources, input drivers
and external receiver.

P30 raises throughput and core density by 4.10% over P24 and 21.31%
over P15. Energy per dot falls by 1.46% and 9.56% respectively.
Compared with P24, P30 uses 1.10% more cell area and 2.58% more
power. Its read is 1.700 ps earlier than P24's and 312.891 ps
earlier than P15's. P24 missed two directed hold checks.

The [input and pulse source estimate](evidence/estimates/sources.json)
charges the routed pin and wire loads at 1.8 V on each rising edge.
Counting coupling once adds 525.133 fJ/dot for P30 and 478.896 fJ/dot
for P24. Including those loads reduces P30's measured VDD saving
from 94.220 to about 48 fJ/dot. The estimate excludes driver losses,
phase generation and receiver storage.

### Standard bursts and stress checks

The standard bursts use eight training, 12 fresh, six challenge and six
holdout words. Training centers the read in the common output window.
The other bursts reuse that delay and the same root offsets. The
coupled ngspice runs use SKY130 HD TT at 1.8 V and 25 °C, 30 ps data
edges, 40 ps control edges, 6 fF per output and a 5 ps maximum step.
The reworked, lookahead and shortened mappings each passed the
[VCS arithmetic bench](../../../wave-array/surfing/single_rail/dot_tb.sv)
on 10,108 consecutive launches with relays treated as wires.

The [checker](pulse_check.py) requires the expected D level throughout
local E and for 30 ps on each side. FAST must lead and trail E by at
least 20 ps at half supply. The checker counts 10%, 50% and 90%
crossings, verifies X and reset before the next FAST pulse, and checks
each remote output within 10% of its rail for 20 ps on either side
of the read. The minima below cover all 32 standard launches. Each
stress column reports a separate 12-word burst at the same read.

| Schedule | Root E (ps) | Min E peak (V) | Min FAST lead (ps) | Min D (ps) | Min read (ps) | Directed | Seed 46293 |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| P24 | 155 | 1.723065 | 45.396 | 32.161 | 174.499 | 2 D misses | — |
| P25 | 138 | 1.630218 | 45.577 | 34.812 | 169.480 | 1 D miss | — |
| P26 | 140 | 1.643745 | 45.378 | 34.810 | 169.492 | Pass | 2 D misses |
| P27 | 116 | 1.709254 | 37.389 | 33.379 | 167.088 | 3 D misses | 3 D misses |
| P28 | 116 | 1.709246 | 37.324 | 48.438 | 158.542 | Pass | Pass |
| P29 | 140 | 1.639970 | 45.550 | 53.375 | 169.550 | Pass | Pass |
| P30 | 116 | 1.693238 | 37.699 | 44.849 | 166.799 | Pass | Pass |

On the split-carry layout, P25 moves the first E rise 17 ps earlier
and shortens the spacing between E rises from 859 to 843 ps.
Its weakest E peak clears the 1.62 V threshold by only 10.218 mV.
The shortest time above that threshold fell from 59.661 ps on P24
to 17.983 ps on P25. P26 keeps both E rises at 1,457 and 2,300 ps,
widens E by 2 ps and delays the next launch by 28 ps.

P27 uses majority gates for five carries, inverts two partial products
and splits E across more buffers. The
[first 1,180 ps trial](evidence/near_ns/p1180e132.json) used 132 ps E.
On training launch 7, `l0_236/D` settled 10.298 ps
after E opened. Moving the first E rise from 1,410 to 1,462 ps and
shortening E to 116 ps left 45.307 ps of setup at that pin. The
tightest margin moved to `l0_37/D` on fresh launch 3.

### Stress and the 1 ns control

The [directed burst](stress.py) repeats a result, toggles all ten
sum bits at 511 → 512 and reverses the carry. All 12 sums matched
at each trained read. At launch 5, `l0_37/D` held its expected level
after E for 15.153 ps on P24 and 10.523 ps on P25. P24 also missed
hold at `l1_42/D` on launch 8 by 1.390 ps. P26 left 35.132 ps at
`l0_37/D`. This directed sequence informed the P26 adjustment.

P27 missed setup at `l0_172/D` on launches 5 and 8. The pin settled
16.150 and 16.141 ps after E opened. On launch 8, `l1_42/D` held
for 29.731 ps, 0.269 ps short of the guard.

P26 and P27 returned all 12 correct sums on random words with seed
46293. On P26, `l0_171/D` settled 68.395 ps after E opened on launch 8.
On launch 9, `l0_260/D` settled only 24.533 ps before E. P27 had
4.194 ps of setup at that same pin on launch 9. It also missed
hold at `l1_42/D` on launches 4 and 9, with 23.104 and 29.732 ps.

P28 and P29 passed 56 launches each. P28 used the directed trace to
refit P27, delaying the first E rise by 65 ps and the next launch
by 80 ps. It passed the directed
replay and the separate seed 46293 check. P29 used both stress
traces to refit P26. It moved both E rises 103 ps later and added
102 ps to the period. Replaying the directed sequence left 34.051 ps
of hold at `l0_37/D`. Replaying seed 46293 left 31.429 ps of setup
at `l0_171/D`, only 1.429 ps above the guard.

The [short carry mapping](rapid.py) speeds up the first bank and
keeps the two-level carry for the high bits. P30 adds two delay
cells to P27 and upsizes `g61`. At 1,220 ps, its tightest D margin
was 44.849 ps on training, 54.857 ps on the directed sequence
and 61.259 ps on seed 46293.

With the schedule frozen, P30 passed 12 new random words with
seed 57441. On launch 11, `l0_172/D` settled 32.582 ps before E
opened. The tightest hold was 62.450 ps at `l1_42/D` on launch 0.
The fixed read at 2,925.799 ps retained at least 166.799 ps of
margin across all seven bursts.

#### Shorter periods on the same route

The [1,160 ps trial](evidence/near_ns/short1160.json) used 110 ps E.
The fit predicted a 1,131 ps minimum, rising to 1,141 ps with the
original X and reset deadlines. On training launch 0, E stayed high
for only 87.278 ps at both `l1_42` and `l1_43`, below the required
90 ps. The shortest pulse measured 80.761 ps.

The [short carry trial](evidence/near_ns/short1000e104.json) used
104 ps E pulses. Fitting the P30 training, fresh, challenge and
directed traces predicted a 1,118 ps minimum at that width.
Even at 97 ps E the estimate was 1,111 ps. At 1,000 ps the first E
rise needed to be at least 1,417.272 ps after launch for setup
and at most 1,307.351 ps for hold. The trial centered E at 1,362 ps.

The eight training launches produced seven E faults and four D
violations on relays with valid pulses. E at `l0_236` lasted only
79.075 ps on launch 0, below the 84 ps minimum. On launch 1,
`l0_172/D` settled 8.988 ps after E opened. Neither short trial
produced a read with 20 ps of margin on each side.

#### Other 1 ns controls

The [1,000 ps control](evidence/near_ns/p1000e138.json) centered
the two E pulses using P25's training, fresh and challenge traces.
The [fit](fit_banks.py) estimated a 1,206 ps minimum. At 1,000 ps
the first bank had about 102 ps of projected deficit on each side
of E. The next word can disturb short paths before the longer paths
settle. In the training transient, `l0_34/D` left its expected rail
19.905 ps before E closed on launch 2. On launch 1, `l1_43/D`
settled 13.665 ps after E opened. Four first-bank and 26 output-bank
D checks failed. The narrowest reset reserve was 1.346 ps.
The eight sums still matched at 2,730.058 ps.

The lookahead layout matched all eight training sums at both
[1,140 ps](evidence/near_ns/look1140e112.json) and
[1,000 ps](evidence/near_ns/look1000e112.json). The first trial
missed three D checks, including setup at `l1_43/D` on launch 1.
The second missed 34. On launch 4, `l0_236/D` changed 22.081 ps
before E closed. On launch 5, `l0_172/D` settled 19.598 ps after
E opened.

At [1,180 ps](evidence/near_ns/look1180e114.json), the lookahead
layout returned all 32 sums correctly at 2,905.809 ps. On holdout
launch 1, `l1_42/D` held for only 22.926 ps. This single miss
rejected the schedule.

## What the timing estimates predicted

On the same P24 SPEF, [paired timing](pulse_schedule.py) compares D
with its own E and FAST leaves. With 190 ps E, 85 ps minimum FAST
lead and 30 ps guard, the estimated period fell from 2,089 to
1,933 ps. The latest D at `l1_42` settles at 1,482 ps relative to
the preceding E rise. Its local E opens 253 ps after the root. Using
the bank's earliest opening at 97 ps adds 156 ps to the required
spacing. The paired estimate still exceeds the tested TT interval.

The [wire model](wire_estimate.py) used 13 dot layouts for fitting.
The [validation](evidence/estimates/wire_validation.json) held out
five others. These mean absolute errors compare TT OpenSTA predictions
with extracted timing at 250 ps E and 110 ps minimum lead.
Each data and clock column covers 1,032 pin bounds. The period
column covers five layouts.

| Wire model | Data error (ps) | Clock error (ps) | Period error (ps) |
| --- | ---: | ---: | ---: |
| Ideal wires | 90.05 | 28.28 | 167.2 |
| Net class and fanout | 22.30 | 6.35 | 76.4 |
| With a prior placement | 22.83 | 5.20 | 63.6 |

The [cut search](evidence/estimates/boundary_search.json) moved
`g273` into the first bank and split its E distribution across three
branches. With 155 ps E and 110 ps minimum lead, the fanout model
estimated 1,847 ps against P24's 1,983 ps. This added one relay and
3.75 µm² of cells.

The [combined search](evidence/estimates/joint.json) also upsized four
carry gates and exchanged two E leaves. All four routes passed the
physical checks. The [best route](evidence/estimates/joint.tar.xz)
cut the extracted estimate from 1,923 to 1,831 ps under the same
settings. Cell area rose from 2,278.435 to 2,295.952 µm² and the
charged-load estimate rose from 927.23 to 985.86 fF per word.
The 1,831 ps transient matched all eight training sums but failed
the E width check on all 16 first-bank leaves. At `l0_259`, E was
high for 134.385 ps on launch 2 against a 135 ps minimum. The lowest
peak was 1.60720 V at `l0_35` on launch 4. Widening E to 180 ps
at 1,856 ps cleared the width check. The reset deadline overlapped
the next FAST opening by up to 7.900 ps on all 16 first-bank relays
across seven launch pairs.

The [routed search](evidence/estimates/closure.json) screened 16
edits and routed three. All three passed equivalence, routing and
antenna checks. Swapping `g258` inputs improved the static estimate
at 138 ps E from 1,906 to 1,895 ps. Applying the routed timing changes
to the 1,330 ps calibration traces raised the projected minimum from
1,212 to 1,238 ps. The charge estimate also rose from 927.23 to
951.68 fF per word. The trace ranking retained P24.

With the P24 mapping fixed, [timing-aware placement](wave_place.py)
cut the estimated period from 1,892 to 1,864 ps at 155 ps E and
50 ps minimum lead. [Spacing](wave_route.py) just `n270` on that
placement cut its coupling from 1.678 to 1.184 fF and the period
estimate to 1,858 ps. Spacing four or 12 nets gave 1,865 and
1,867 ps. All four routes passed the physical checks.

### Corner sensitivity

The corner screen scales a 15 fF TT relay probe by the delay ratios
of a 10 fF HD clock buffer. The retimed period bounds below are in ps,
before the leaf-width checks. Each corner gets one set of offsets
and one read delay. The stressed columns also cover 0.8×, 1× and 1.2×
wire R and C, ±10 ps independent edge jitter and ±5% arrival variation.

| Corner | [P26](evidence/estimates/corners.json) nominal | P26 stressed | [P30](evidence/estimates/corners_p30.json) nominal | P30 stressed |
| --- | ---: | ---: | ---: | ---: |
| FF, 1.95 V, −40 °C | 1,195 | 1,448 | 1,198 | 1,446 |
| TT, 1.8 V, 25 °C | 1,865 | 2,198 | 1,889 | 2,204 |
| SS, 1.4 V, −40 °C | 7,498 | 8,622 | 6,959 | 8,013 |
| One schedule across all three | 8,660 | 9,607 | 8,231 | 9,108 |

Both fixed schedules fail the proxy screen even at TT, where ngspice
passed the 12 fresh words. With the TT offsets and reads unchanged,
both dots returned the first four directed sums correctly at FF.
P26 missed two hold checks. P30 missed five, including `l0_34/D`
changing 22.856 ps before E closed on launch 2. P30's reset deadline
also overlapped the next FAST opening on all 15 first-bank relays
across three launch pairs.

At SS, all 25 E leaves on each layout stayed below 10% of supply.
The highest peaks were 0.066022 V on P26 and 0.015827 V on P30.
Every FAST leaf missed crossings and both dots returned four zeros.

## Shared 2×2 tile

The [P15 tile](evidence/tile.json) and [P24 tile](evidence/tile_split.json)
each launch 64 operand bits and read all four sums together. Both passed
the four standard bursts at TT. Each also passed the 10,160-launch VCS
arithmetic bench with the relays treated as wires. A projection
multiplies a dot's areas and energy by four and keeps its period.
Only dot (0, 0) in the shared tile sees the original fresh words
in order. The other three use
different [row and column pairs](tile_vectors.py).

| 2×2 implementation | Period (ps) | Read (ps) | Core (µm²) | Gtiles/s | Gtiles/s/mm² of core | pJ/tile |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| P15 · Four copies, projected | 1,480 | 3,238.690 | 18,893.12 | 0.676 | 35.76 | 28.162348 |
| P15 · Shared, measured | 1,850 | 3,856.962 | 20,169.34 | 0.541 | 26.80 | 30.555632 |
| P24 · Four copies, projected | 1,270 | 2,927.499 | 18,893.12 | 0.787 | 41.68 | 25.846596 |
| P24 · Shared, measured | 1,700 | 3,312.146 | 19,526.23 | 0.588 | 30.13 | 28.370809 |
| P24 · [Refit, measured](evidence/tile_split_1550.json) | 1,550 | 3,302.796 | 19,526.23 | 0.645 | 33.04 | 27.785387 |

The shared P24 layout uses 9,113.741 µm² of cells and 100 relays.
Refitting the pulse schedule on the same route raised the minimum
D margin from 36.915 to 71.819 ps and the read margin from 195.180
to 227.414 ps. At 1,550 ps the tile delivered 19.35% more results
per second than shared P15 and used 9.07% less energy per tile.
Power rose from 16.517 to 17.926 mW.

The table uses the same nine occupied periods, launches 3–11.
At 1,700 ps the first read precedes launch 2. Including that extra
occupied period gives 28.462896 pJ/tile over ten periods.
