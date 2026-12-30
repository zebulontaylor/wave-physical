# Measure arrival-time correction on a routed dot

Moving the launch edge in opposite directions separated transmitted data by
**39.30 ps** at the median. The median separation fell to **5.51 ps** at
the ten receiver inputs. All six ten-bit results were readable 1,900,
1,920 and 1,940 ps after each nominal root edge. This experiment uses
the [routed standalone dot](../compact_route/dot4_tight.json) at
SKY130 TT, 1.8 V and 25 °C with launches 640 ps apart.
The timing wave corrects the leading edge at the first AND through
both PMOS precharge release and NMOS boost. Release has the larger
effect. At the final bit-0 relay the timing wave arrives too late to
move the leading edge appreciably.

## Move the launch tap

The [fixture](fixture.py) adds a series voltage at the positive input
of the transmitter tap `Xb0_0`. It adds the difference between a shifted
copy of the root and the original root. On zero-based launches 1, 3
and 5 it advances the rising ramp by 20 ps in [one run](evidence/early.json)
and delays it by 20 ps in [another](evidence/late.json). The negative
input still comes from the physical ladder. The original root, falling
ramps, data and reset sources are fixed. This moves the leading edge
and changes pulse width. For example, on launch 1, the tap high time
changed from 265.6 to 223.8 ps. The injected node stayed between
−12 mV and 1.802 V.

The table compares the same rail and launch in both runs at 50% of
supply. These are absolute changes in arrival time. A stage pools its
gates across the three moved launches. Bits reach receivers from
different levels, so the last level covers only two of the ten outputs.
Q counts just the nine stored transitions on those launches.

| Observation | Events | Median change (ps) | Largest change (ps) |
| --- | ---: | ---: | ---: |
| Injected tap input | 3 | 40.01 | 40.02 |
| Ladder input | 3 | 0.01 | 0.01 |
| TX data outputs | 192 | 39.30 | 41.34 |
| First products | 192 | 29.85 | 36.42 |
| Level 2 | 135 | 19.92 | 30.33 |
| Level 3 | 99 | 14.72 | 27.83 |
| Level 6 | 42 | 7.68 | 10.07 |
| Level 9 | 36 | 5.51 | 9.29 |
| Level 11 | 6 | 3.27 | 5.12 |
| Receiver pins | 30 | 5.51 | 9.29 |
| Stored Q transitions | 9 | 5.77 | 8.26 |

A [zero-shift fixture](evidence/zero.json) reproduced the [original
circuit](evidence/base.json) within 0.01 ps across the TX, receiver and
Q crossings. With the ±20 ps stimulus the unshifted launches 0, 2 and 4
showed median changes of 0.012 ps at TX and 0.123 ps at the receivers.
Each waveform uses a 5 ps maximum transient step. Fractional picoseconds
come from linear interpolation and allow comparison of these traces.

## Isolate the boost transistors

The [cell models](../autocell/tight.spice) have two functions on `fast`.
A falling edge turns on PMOS precharge at the evaluation nodes. A rising
edge releases precharge and turns on two 0.8 µm NMOS devices between VDD
and the output rails. The [early](evidence/no_boost_early.json) and
[late](evidence/no_boost_late.json) controls ground just those NMOS
gates on all 13 cells feeding bit 0. The four partial products, two
parity gates and seven relays retain their 26 precharge transistors
on the timing wave. Every routed element, explicit cell capacitance and
other transistor connection stays fixed. Disconnecting the boost gates
changes the intrinsic capacitance seen by the timing tree.

For a fixed assist setting, compare the *same* gate between the early and
late launches. Define Δ as late time minus early time. The two local
columns below report median absolute **Δinput − Δfast** and
**Δoutput − Δfast** in ps. The input time is when the relevant physical
sink pins have crossed 50% for the selected branch. For an AND this
uses the first false operand or the last true operand. For parity
it uses the last operand. For majority it uses the second agreeing
operand. Subtract the measured local timing movement event by event
before taking absolute values or aggregating.

| Bit 0 stage | Boost on, input → output (ps) | Boost clamped, input → output (ps) |
| --- | ---: | ---: |
| Four AND gates | 35.92 → 26.97 | 36.59 → 29.54 |
| Three-input parity and relay | 27.70 → 17.04 | 29.30 → 19.73 |
| Two-input parity | 15.64 → 12.74 | 20.84 → 18.03 |
| First relay after parity | 13.03 → 10.35 | 17.95 → 14.33 |
| Last relay | 6.68 → 6.59 | 8.99 → 9.22 |

At the receiver, bit 0 moved by **8.26 ps with boost** and **11.00 ps
with boost clamped** at the median. The transmitter changes in the two
experiments were both 39.30 ps at the median. At fixed launch phase,
clamping moved the 13 local timing inputs by 1.28 ps at the median
and at most 3.38 ps. In this path boost reduced the remaining
separation by about a quarter, including the effects of changed loading.
Most of the reduction from TX to receiver survives with boost clamped.

Every full-dot case passed. The common Q band started at 1,847.5 ps.
With boost it ended at 1,977.5 ps on the early run and 1,987.5 ps on
the late run. Clamping moved those ends to 1,982.5 and 1,992.5 ps.
The highest data reset trough was 0.0663 V, the lowest data peak was
1.754 V and the weakest timing leaf reached 1.694 V. Across all five
handoffs in each case every new TX pair rose at least 109.5 ps before
the first preceding result reached a receiver.

## Move device gates independently

In a [local replay](local.py), two cells see the actual operand and
aggressor histories recorded by the unperturbed dot. Each keeps its
output wires and immediate transistor loads. For AND 64 these are
majority 128 and parity 129. For relay 294 the load is receiver 0.
The two probes are independent. Ideal sources replay the remaining
boundary voltages, including the load outputs. Their four rail trees
include eight resistors and 48 capacitors. Eight unsaved neighboring
wire points use the closest saved voltage on the same net, up to
3.16 Ω away.

Two copies of each recorded `fast` waveform drive the PMOS release
gates and NMOS boost gates separately. The parasitic capacitors
stay on the original waveform. The [seven replay cases](replay.json)
use the original timing or move only one set of gates or both by
±20 ps for all six launches. The selected 10%, 50% and 90% leading-edge
crossings move together. All falling ramps keep their original
timing. The table reports median signed output movement over the six
pairs. Moving the device gates together includes their interaction.

| Cell | PMOS release alone (ps) | NMOS boost alone (ps) | Both (ps) | Largest unshifted replay error vs dot (ps) |
| --- | ---: | ---: | ---: | ---: |
| First AND 64 | +6.23 | +2.31 | +8.38 | 0.09 |
| Last relay 294 | −0.11 | +0.03 | −0.09 | 0.05 |

At the first AND the timing wave pulls the rising output toward its
own arrival time, even with the inputs fixed. The PMOS contribution
is larger. The boost contribution varies from 1.35 to 2.81 ps.
At the last relay the nominal output crosses half supply 96–129 ps
before its local timing edge. Its changes of at most 0.15 ps under
either intervention are small compared with the 40 ps stimulus.
The last relay still needs time to recover before another word.
These gate controls retain the transistors. Any proposed area saving
from omitting boost would need a new layout and timing check.

Repeating all seven local cases with a [1 ps maximum step](replay_step1.json)
in place of 2 ps changed the reported medians by at most 0.005 ps
and individual shifts by at most 0.010 ps. Both use the same sampled
5 ps full-dot input traces.

## What the checks cover

Each full dot uses the [coupled baseline](../compact_rc/evidence/tight640_coupled.json)
with 387 generated active cells, 2,163 wire resistors and 6,936
explicit coupling capacitors. The input data ramp centers stay 70 ps
after the root. The sums are 0, 900, 123, 552, 471 and 471. Per case
the [pulse checker](../compact_wire/measure.py) examines 1,836 driver
pulses, 3,204 logic input pulses, 60 receiver input pulses, 1,644
timing leaf pulses and 72 tap pulses. It checks rail order, inactive
rails, 90% peaks and recovery below 10%. The common Q band intersects
all 60 sampled 10% or 90% validity windows. The read center stays fixed
at three periods.

The [route](../compact_route/README.md) has an OpenRCX self-loop omission
at one receiver clear pin. The model uses ideal supplies, external data,
clock and reset sources and 6 fF Q loads. It includes 500.54 fF of
intended padding at 28 reserved sites. The [assembled masks](../assembly/README.md)
have landing shapes at those sites without the capacitor devices. This
study combines extracted cell models and signal SPEF. It covers one
six-word burst, a single dot and a coherent launch disturbance. It
doesn't establish a 2×2 tile margin, register timing, local variation
tolerance or yield.

## Reproduce the comparison

Run from `wave-physical` to check the archived [results](results.json).
The test rebuilds the logic graph, validates the signed pulse events and
recomputes the table statistics from [the six cases](evidence). Each
`rise_fs` data array holds interpolated 50% arrival times in femtoseconds,
positive for the true rail and negative for the false rail. Input pairs
follow the graph's gate order and then argument order.

```sh
python3 -BS -m unittest surfing.routed_tracking.test_routed_tracking
```

To regenerate the evidence, first [generate the route](../compact_route/README.md#generate-the-cells-and-route-a-dot)
and [prepare ngspice](../README.md#reproduce). The commands below run
all six simulations serially in a new directory. Each case has a
`trace.raw` and `run.log`. Omit `--simulate` to remeasure existing runs.

```sh
dir=$(mktemp -d /dev/shm/routed_tracking.XXXXXX)
nice -n 15 python3 -BS surfing/routed_tracking/measure.py \
  --scratch "$dir" --out "$dir" --simulate \
  base zero early late no_boost_early no_boost_late
python3 -BS surfing/routed_tracking/compare.py --from-dir "$dir" --out "$dir/results.json"
```

Run the two local probes at both step limits. This replay checks the
baseline sample hash first.

```sh
nice -n 15 python3 -BS surfing/routed_tracking/local.py \
  --base "$dir/base" --scratch "$dir/replay"
nice -n 15 python3 -BS surfing/routed_tracking/local.py \
  --base "$dir/base" --scratch "$dir/replay_step1" --step 1
```
