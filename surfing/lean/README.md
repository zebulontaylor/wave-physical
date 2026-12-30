# Traveling-pulse recharge on a 2×2 arithmetic tile

Each of the four outputs sums four products of unsigned four-bit operands.
The tile accepts a 64-bit input and writes four 10-bit results. A pair of
return-to-zero rails carries each internal bit. The two rails encode 1 and 0,
so a missing pulse loses the transaction even when the old receiver value
matches the expected result.

[The measurements](results.json) include rejected runs. Use `accepted` to
select cases that pass the full pulse, launch and receiver checks. In each
case six input words use one fixed period with no bubbles. The last two
words are identical. The source sequence, output crossings and sample
hashes are in [the traces](traces).

## Gates

[The rail circuit](rail.spice) uses the local positive timing pulse twice.
The rising edge disables the PMOS that charges dynamic node `g`. The
same edge turns on an NMOS that biases the output upward while the data
network discharges `g`. This speeds an input arriving near the timing
pulse. A sufficiently strong, early data input can still discharge `g`
against the PMOS. When the timing pulse falls, the PMOS starts recharging
`g`. If the data path is still conducting, the devices draw current until
that path turns off. Both rails must recover before the next transaction.

This connection removes three delay inverters and the second reset PMOS
on each rail. The output inverter, bias NMOS, recharge PMOS and evaluation
network remain. All widths below are in µm. The final gates have a 1.2
recharge PMOS, a 0.8 bias NMOS and a 1.0/2.0 output inverter. Stacked
evaluation devices have width 1.5.

| Gate | Earlier MOS count | Final MOS count | Evaluation path |
|---|---:|---:|---|
| Relay | 26 | 10 | One 1.0 NMOS per rail |
| AND | 30 | 12 | Both true inputs in series, either false input through its own 1.0 NMOS |
| XOR | 30 | 16 | Two two-input stacks on each rail |
| Majority | 34 | 20 | Three two-input stacks on each rail |
| Three-input XOR | 34 | 20 | Dual parity selection network and two cross-coupled 0.42 PMOS keepers |

The AND can produce a false result before its second input arrives.
[Timing measurements](diagnose.py) use the first conducting false branch,
the second agreeing input for majority and the last required input for
the other operations. The three-input XOR keeps the unselected drain high
as internal nodes share charge.

[The profiles](family.py) retain `primary` with a stacked relay and
1.4 recharge devices. `short` uses the single-device paths above but gives
the parity gate a 0.8 recharge PMOS. In the extracted `short` dot the
worst between-event sample reached 0.237231 V at `t234/n234`, above the
0.18 V limit. `strong` increases that PMOS to 1.2. The smaller `inset`
drawing implements the same transistor graph. See [the layout checks](../dense)
for the corresponding cells and LEF views.

## What the timing pulse changes

[The isolated gates](transitions.json) cover every ordered transition,
including repetitions, on all five extracted inset gates. Both outputs
have 6 or 11 fF loads. At TT, 1.8 V and 25 °C the input widths are
180 ps with 80 ps ramps, the timing width is 244 ps and the period
is 480 ps. The timing edge coincides with data or moves 30 ps earlier
or later. A separate run advances one input by 30 ps in rotation.
Each stimulated run ends with a timing pulse alone.

Across 1,304 such transitions the minimum active peak was 1.861 V.
The maximum inactive level during an active pulse was 0.532 V, and
the timing-only peak was 0.210 V. Between events the worst joint low
sample was 0.012 V and both dynamic nodes reached at least 1.740 V.
With the timing input grounded, the three-input XOR failed at 180 ps
at both loads. At 11 fF it produced only 47 of 65 pulses above half
supply. All 65 passed at either load with 270 ps inputs.

[The relay experiment](phase.json) uses five extracted inset relays, each
with 6 fF per output plus the next gate where present. A pair of inverters
per stage and the original tap shapers make the traveling pulse from a
single 480 ps root. Each tap sees one real relay and 16 fF including
padding. The first data edge is centered 90 ps after the root. Moving it
±30 ps gives this maximum early-to-late separation over all six launches.

| Control | Input | Relay 1 | 2 | 3 | 4 | 5 |
|---|---:|---:|---:|---:|---:|---:|
| Assist and timed recharge | 60 | 51.54 | 39.15 | 26.15 | 15.01 | 8.30 |
| Only timed recharge | 60 | 59.65 | 58.91 | 57.93 | 56.40 | 54.46 |

All values are ps. Both controls pass full-swing and recovery checks.
The second control grounds the bias transistor gates. The source and
timing circuit stay fixed. The change in intrinsic gate loading moves the
tap waveforms, so each row compares early and late launches within the
same circuit. The largest within-row tap movement is 0.50 ps. Grounding
both timing-controlled gates leaves a weak pulse in stage two and loses
it in stage three. The chain requires timed recharge for these inputs.

A 0.1 Ω series probe in each recharge supply leg measures the recharge
current. With assistance, total supply energy including timing is
1.924–1.946 pJ per launch for this five-stage test. The recharge legs
account for 0.124–0.138 pJ. During samples where an evaluation input
exceeds half supply and the tap is below half supply, their positive
current accounts for 0.010–0.016 pJ. This last number includes capacitive
charging. It cannot distinguish all short-circuit current.

## Tile circuit and checks

The `cut2` graph uses the [pruned timing trees](../compact/design.py) and
allows earlier sums to enter storage up to two levels ahead of the carry.
The [tail3 experiment](relays.py) restores two relay levels on bit 0 and
one level on each of bits 1 and 2 of every result. This adds 16 physical
dual-rail gates. Removing those output identities recovers the exact
`cut2` graph. Every physical edge still advances one level, with fanout
one or two. The 0.95 µm timing variant changes 96 inverter widths after
the first two pairs on each spine. The launch stages stay fixed.

The `_gds` cases use Magic-extracted transistor geometry and capacitance
for the five arithmetic cells. The four timing spines, distribution
buffers, 64 transmitters and 40 receivers use schematic transistors.
Each data rail has 1 fF of wire load or 3 fF at a receiver. Every receiver
Q drives 6 fF. The timing trees use their explicit branch and leaf wire RC
and all balancing loads. No tile placement, routed data wires, supply
impedance or external capture flops enter these transients. The
[area calculation](../area/dense.json) adds a budget for 104 boundary flops
and clock cells. A successful read shows when Q is valid on the loaded
receiver. Actual flip-flop capture requires separate clock and slew checks.

Each case checks both polarities of every gate and physical TX output,
including aliases. The selected rail must reach 90% of supply, the other
must stay below 50% during the pulse and both must fall below 10%
between events. Each rising edge must stay within half a period of its
own timing leaf. The result bits enter independent storage, so there is
no requirement for a simultaneous low interval across all 40 results.
Every changed input ramp must sit wholly between successive 10% TX
pulse crossings. Reads require every bit to match at 10/90% limits
with at least 20 ps of stable samples on either side. The nominal
three-period read and any phase-adjusted read share the same sample hash.

A case label ending in `_d70` places each changed input's 30 ps ramp
center 70 ps after the associated root edge. The suffix `_s20` reads
20 ps after the three-period edge. In the early `pruned_primary`
control, ramp centers were 96 ps before the root. The arithmetic and
stored words passed, but one new ramp started 12.384 ps before the
previous launch fell below 10%. Its `accepted` field is false.

## Nominal measurements

The table gives the intersection of all six stored-word windows. Each
selected read has to leave at least 20 ps on each side. The read time
is measured from the launch root, in ps.

| Graph and arithmetic view | Period (ps) | Common Q window (ps) | Read (ps) | Guard before / after (ps) |
|---|---:|---:|---:|---:|
| `cut2` strong schematic | 480 | 1297.5–1412.5 | 1360 | 62.5 / 52.5 |
| `cut2` strong extracted | 480 | 1432.5–1487.5 | 1460 | 27.5 / 27.5 |
| `cut2` inset extracted | 480 | 1467.5–1492.5 | 1480 | 12.5 / 12.5, rejected |
| `cut2` inset extracted | 520 | 1442.5–1532.5 | 1500 | 57.5 / 32.5 |
| `tail3_w095` inset extracted | 480 | 1437.5–1582.5 | 1500 | 62.5 / 82.5 |
| `tail3_w095` inset extracted | 460 | 1437.5–1562.5 | 1500 | 62.5 / 62.5 |
| `tail3_w095` inset extracted | 440 | 1437.5–1547.5 | 1500 | 62.5 / 47.5 |

[The trimmed 480 ps tile](traces/tail3_w095_inset_gds_tt_480_d70_s60.json)
delivered all 7,440 data pulses, 6,288 local timing pulses and 240 stored
bits. At least 215 arithmetic gates from the previous input stayed high
throughout the next transmitter rise span. Even the last new partial
product rose at least 129.229 ps before the first old output. The minimum
measured overlap of an enabling data path with its assist pulse was
100.616 ps. Worst joint low voltage was 0.01621 V. The data rails
reached −0.088 V and 1.886 V on a 1.8 V supply. These are simulated
excursions, with no reliability qualification. Integrating the supply
current over the transient and dividing by six gives 204.266 pJ per
launch. This includes the timing network and receivers. It excludes
ideal source drivers and external capture.

The same raw transient gives 2.5 ps before the exact three-period
edge at 1440 ps, so that edge fails the guard. A [1540 ps read](traces/tail3_w095_inset_gds_tt_480_d70_s100.json)
also passes, with 102.5 and 42.5 ps of guard. All these windows
describe this six-word burst. Further input patterns can close them.

### Area and capture

The 248 relays and 736 arithmetic cells in `tail3_w095` share 392
timing cells and 116 balancing capacitors totaling 1966.35 fF. They use
the same inverter footprints as the untrimmed layout. The full deck
contains 18,224 schematic MOS devices. The layout budget is
52,210.0736 µm² for the simulated circuit or 54,430.9536 µm² including
the boundary allowance. That is 47.7% below the matched `cut2` budget
with the earlier feedback-reset family, at 104,018.512 µm². The
104-flop allowance does not establish a realizable capture tree.
The 480 ps throughput per budgeted area is only 0.87% above the
`pipe2d` reference at 2400 ps and 10,981 µm². Actual routing or
additional capture costs can erase that margin.

[The sampled voltage limits](limits.json) also group equal-weight bits
from all four dots. For a setup and hold pair, subtract hold from the
end of each valid interval and add setup to its beginning. Use the
longest consecutive group with a common integer-ps read, then repeat
for the next weight. The first group reaches as far as any feasible
first group can, so no shorter prefix can reduce the number of groups.

With the [single-bank timing budget](../readout/measure.py) of 179 ps
setup and 38 ps hold, the trimmed 480 ps result needs two groups.
Weights 0–6 allow reads at 1452–1544 ps and weights 7–9 allow reads
at 1617–1664 ps. The maximum measured Q slew from 20% to 80% is
35.616 ps. The same screen on the shorter `cut2` inset circuit at
480 ps requires four groups. At 520 ps it needs two. The minimum clock
high and low budgets are 209 and 247 ps. They alone require at least
456 ps between single-bank capture events. This screen has no clock
generation cost or measured clock slew. See [the readout study](../readout)
for explicit capture cells.

### Shorter periods

At 440 ps, `cut2` inset lost one pulse on each of five three-input
XORs in levels 10 and 11. Of the timing leaves, 232 had at least one
peak below 1.62 V. At 430 ps, untrimmed `tail3` lost data on nine
three-input XORs and two relays. Changing only the receiver phase cannot
recover these arithmetic pulses.

[The duty-cycle probe](duty.json) keeps one complete spine and its
twelve timing trees. The eight extracted gates on the branch containing
`f520` receive their input waveforms from the 440 ps `cut2` run. Their
outputs drive 11 fF each. The other timing leaves drive 7 fF proxies.
The replay keeps quiet-rail disturbances and approximates each original
input sample to within 20 mV. The following values are minimum `f520`
peaks in volts over six pulses.

| Post-launch NMOS width (µm) | 220 ps high | 240 ps high | 255 ps high |
|---|---:|---:|---:|
| 1.15 | 1.617 | 1.643 | 1.602 |
| 0.95 | 1.648 | 1.631 | 1.570 |

The corresponding 1.15 µm, 220 ps result on the connected circuit was
1.614 V. Widening the positive pulse eventually shortens recovery and
reduces the peak. The proxy branches can also have lower peaks. Only a
full connected run can check the arithmetic and all leaves together.

At a 440 ps period, the full `tail3` tile with a 240 ps high pulse
and 1.15 µm timing drive still lost four parity pulses. Eight level-6
timing leaves missed 90%. With a 220 ps high pulse and 0.95 µm drive,
[the full 440 ps arithmetic](traces/tail3_w095_inset_gds_tt_440_d70_s180.json)
passed. The minimum input guard was 79.36 ps and the largest joint low
sample was 0.047746 V. All 7,440 data pulses and 6,288 timing pulses
passed, with at least 293 older arithmetic gates high throughout each
new launch. The last new partial product led the first old result by
at least 170.619 ps.

The weakest 440 ps timing pulse reached **1.62080 V** on `f989`, just
0.8 mV over the 1.62 V threshold. Forty timing pulses were within
10 mV of that threshold. The [voltage report](limits.json) includes
the samples around the minimum. This is a narrow nominal pass at a
5 ps simulation step. At 480 ps the weakest pulse reached 1.68677 V.
The 440 ps rate gives 10.04% more throughput per budgeted area than
`pipe2d` before capture. The single-bank budget above excludes a 440 ps
period regardless of the read phase.

At [460 ps](traces/tail3_w095_inset_gds_tt_460_d70_s120.json) the
minimum timing peak improved to 1.65761 V on `f991`. At least 205
older gates stayed high during the next launch and the last new
partial product led the first old result by at least 149.552 ps.
The single-bank screen leaves 4 ps of period margin. It still needs
two read phases, one at 1452–1524 ps and another at 1617–1644 ps.

The [corner sweeps](../lean_pvt), [threshold-offset trials](../lean_ocv)
and [routed-wire tests](../compact_wire) apply different stresses and
sometimes use different timing widths or relay counts. The routed-wire
480 ps experiment lost launch pulses. Its result precludes treating the
lumped-load rates above as demonstrated routing performance.

## Reproduce the measurements

Run from `wave-physical`. The offline tests check generation, exact
deck and library hashes, directed-transition coverage, phase controls,
area links, timing thresholds and arithmetic decoding.

```sh
python3 -BS -m unittest surfing.lean.test_lean
```

For new transients use the [pinned device models](../models.sha256) and
ngspice. The measurements here use ngspice 45.2, one thread, TT at
25 °C and 1.8 V. The maximum step is 5 ps on the tile and 1 ps on
the relay chain. Run the following commands serially. Each
`--simulate` invocation replaces its raw trace under
`build/surfing/lean`. An additional read reuses the same transient.

```sh
python3 -B surfing/lean/characterize.py inset_gds --loads 6 11 --out surfing/lean/transitions.json
python3 -B surfing/lean/phase.py inset_gds --out surfing/lean/phase.json
python3 -B surfing/lean/archive.py tail3_w095_inset_gds_tt_480_d70 --simulate
python3 -B surfing/lean/archive.py tail3_w095_inset_gds_tt_480_d70_s60
python3 -B surfing/lean/archive.py tail3_w095_inset_gds_tt_480_d70_s100
python3 -B surfing/lean/archive.py summary
```

[The case list](archive.py) gives the other schedules. Each archived
rejection is also a measurement. For a standalone pass/fail exit code
use `connected.py`. This command rechecks the archived 1500 ps read
after the example above.

```sh
python3 -B surfing/lean/connected.py tail3_w095 inset_gds 480 --offset 70 --shift 60 --remeasure
python3 -B surfing/lean/limits.py tail3_w095_inset_gds_tt_480_d70_s60
python3 -B surfing/lean/duty.py --stimulus surfing/lean/duty.json
```

The final command reuses the recorded branch inputs. To regenerate those
inputs, first simulate `cut2_inset_gds_tt_440_d70`, then run
`duty.py` without `--stimulus`.
