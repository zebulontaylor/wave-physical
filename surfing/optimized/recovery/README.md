# How much of the gap can the last buffer use?

Gate 1779 repeats a pulse from gate 1710 into output latch 39. This
[buffer](../../cells/dual.spice) gives the smallest fitted recovery
margin on the 10,240-word TT 450 and 460 ps streams. The spacing at
its input can be shorter than the root period because successive words
take different paths through the preceding arithmetic.

At 450 ps the tightest pair reaches the buffer **385.673 ps apart**.
The first output pulse stays high for 149.826 ps at half supply. The
low interval before the next output pulse is 244.969 ps. The
[loaded transistor probe](results.json) breaks down that low interval
using the 8401 to 8402 transition, counting launches from zero.

| Part of the gap | Time (ps) | End marker |
| --- | ---: | --- |
| Output returns low | 19.801 | Active rail crosses 10% of supply |
| Reset finishes | 75.806 | Both rails below 10%, both dynamic nodes and both reset controls above 90% |
| Ready before the next trigger | 74.179 | Next input reaches half supply |
| Next pulse propagates | 75.183 | Next output reaches half supply |

The dynamic node had already recharged above 90% when the output
crossed half supply on its falling edge. The reset control `xf.pre`
was last to return high. The 74.179 ps interval is the time the
buffer was ready before this particular input. It gives a local bound
on reducing the spacing while retaining that reset criterion.
Adjacent gates and the launch and receiver circuits have their own
limits.

## Why the fitted warning is conservative here

The [original cell test](../../cells/characterize.py) uses the slowest
observed return to the 10/90% bands over the assist phase sweep. It
adds one timestep to the last unready sample and rounds up to a whole
picosecond. The TT fanout-one buffer uses a 6 fF capacitor, 180 ps
inputs, 244 ps assist pulses and 80 ps linear edges. The resulting
guard is 388 ps from input trigger to readiness.
[Curve fitting](../../fitted/fit.py) retains this recovery bound even
when the fitted pulse width and delay differ.

The [probe](study.py) replaces the output capacitor with the tile's
3 fF per rail and its [receiver](../../io/io.spice) driving 6 fF.
It applies the predicted input and assist crossing times for five
consecutive launches, with 80 ps linear edges. The middle pair has
the same zero value twice in all four trials.

| TT period (ps) | Launches | Trigger separation (ps) | Fitted margin (ps) | Trigger to ready (ps) | Time ready before next input (ps) |
| ---: | --- | ---: | ---: | ---: | ---: |
| 460 | 202 → 203 | 397.028 | 9.028 | 312.364 | 84.664 |
| 460 | 8401 → 8402 | 395.338 | 7.338 | 311.870 | 83.468 |
| 450 | 202 → 203 | 387.366 | −0.634 | 311.990 | 75.376 |
| 450 | 8401 → 8402 | 385.673 | −2.327 | 311.494 | 74.179 |

The first 450 ps warning is for
`0x7d3f249d2e8f64f4` → `0x28036f65d5efc73d`. The smallest margin is
for `0xcce55bcacb9a8479` → `0x122aeafbf6418f31`. On this last pair the
measured readiness time is 76.506 ps shorter than the fitted guard.
These local tests leave the [long-stream recovery warning](../rates/tt450/replay.json)
in place. The probe uses the model's pulse timings for the two
sequences. The 450 and 460 ps full tile runs used the standard burst.

As a separate check, the probe replays the sampled analog voltages
at `t1710`, `n1710` and `f1779` from the complete six-word 450 ps and
[centered 460 ps](../rates/fanout_tt_tile_taper_wn1.15_460ps_d41.json)
runs. At a 1 ps maximum step, output rail and Q crossings match the
full tile within 0.273 ps. The internal nodes are observed in the probe.
In the first centered 460 ps interval the output was high for 150.811 ps,
the visible gap was 313.427 ps and the buffer was ready for 139.826 ps
before its next input. The quoted crossing times use interpolation.
Readiness is the first qualifying sample after the falling edge.

## Shorten one interval

The local stress test advances the last two input and assist pulses
together, leaving every width and phase relationship intact. Advancing
them by 60 ps gives 325.673 ps between triggers and 13.5 ps to spare
after reset. At an 80 ps advance, the reset test no longer passes
before the next input. The pulses still separate even at the largest
tested advance of 130 ps. At 255.673 ps spacing the linear input
ramps have only 5.606 ps between them. A receiver holding a repeated
zero alone cannot distinguish these cases. The pulse checks count
both rails and measure their peaks and intervening valleys.

To reduce the spacing, keep the input changes between launch pulses
and characterize the recovery bound by actual load, pulse width and
phase. For this one case 325.673 ps is the smallest tested spacing
with full reset. Applying that number to every gate or shortening
the global period by 60 ps would require separate whole-tile checks.

## Check early and late warnings at a 400 ps period

The [two connected tile runs](../rates/README.md#test-a-shorter-400-ps-period)
use the same clock, +70 ps input midpoint and 4T read. The second
replays the all-zero to all-one change and the transition from
`0xcce55bcacb9a8479` to `0x122aeafbf6418f31`. Both runs capture every
logic rail and assist pulse. To check the state of the internal
nodes, the [smaller circuit](cone.py) retains 73 gates and all 12
receivers downstream of gates 512, 1664 and 1779. These include
majority gate 1710, which drives 1779. It uses the original loads and
replays the 32 incoming rail pairs and 73 local assist voltages with
piecewise linear sources at the full tile's sample times.

The probe uses a maximum 1 ps timestep. For each of the five gaps per
gate it finds the first sample after the output falls to half supply
where both outputs are below 10% and both dynamic and both reset nodes
are above 90%. The time from this sample to the next enabling input's
half-supply crossing measures the available reset margin. A rising input
can begin discharging the next dynamic node before it reaches half
supply. The `ready_window_ps` field counts only the uninterrupted time
inside all six bands up to the last sample before that trigger.

Across the [two probe runs](cones.json), all 730 intervals reached
the reset bands. The table rejects 26 of the 365 full-tile intervals
in the standard run and 34 of 365 in the directed run. The two runs
share their first transition. All 12 stored bits matched at every
4T read. The 1,820 half-supply crossings on the probes' output rails
and receiver pins matched their full-tile counterparts within 1.104 ps.

| Run and transition | Gate | Full-tile trigger spacing (ps) | Table requirement (ps) | Probe spacing (ps) | Probe trigger to ready (ps) | Ready before next trigger (ps) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Both, 0 → 1 | 512 | 390.965 | 392 | 390.965 | 321.982 | 68.983 |
| Standard, 3 → 4 | 1664 | 373.587 | 395 | 373.587 | 354.842 | 18.745 |
| Directed, 8401 → 8402 | 1664 | 362.642 | 395 | 362.642 | 353.873 | 8.769 |
| Directed, 8401 → 8402 | 1710 | 344.030 | 392 | 344.069 | 330.956 | 13.113 |
| Directed, 8401 → 8402 | 1779 | 347.220 | 388 | 347.134 | 312.057 | 35.077 |

Gate 1664 has the smallest measured reset margin. Its majority inputs
change from `010` to `000`. After a high pulse lasting 181.908 ps,
its **189.714 ps low interval** comprises 23.604 ps returning below
10%, 74.944 ps until reset completes, 8.769 ps ready before the next
trigger and 82.397 ps propagating that trigger. The uninterrupted
sampled window inside the reset bands spans 8 ps. Gate 1710 has the
largest table shortfall, 47.970 ps, even though it completes reset
earlier relative to its own next trigger. The worst table warning
therefore picks a different gate from the tightest measured reset.

At buffer 1779 the long fitted stream predicts 337.071 ps between
triggers on words 8401 and 8402. The short directed sequence gives
336.990 ps in the model because this pair sees the fourth and fifth
local timing pulses instead of the repeated final trajectory. The
connected tile gives 347.220 ps. This difference in arrivals explains
about 10 ps of the discrepancy in predicted margin. The rest comes
mostly from the 388 ps table requirement, 75.943 ps longer than the
312.057 ps the loaded buffer needed to reset in the probe.

## Which warnings have comparable measurements?

The [screening script](screening.py) reconstructs trigger times in the
10,240-word stream by adding the native replay's assist phase to the
measured local leaf edge. It recovers the original recovery checks by
comparing successive triggers with the previous operand pattern's
table entry. It leaves those checks unchanged.

For each warning it first looks for the same gate and the same ordered
pair of operand patterns in the two probe runs. It compares the fitted
spacing with the **largest measured trigger-to-ready time** among those
matches. A separate estimate includes other instances of the same gate
type when the input driver types and fanouts match in pin order, and the
output drives the same types of load at the same pin positions. Both
estimates require the same before and after patterns. Matching these
properties still leaves differences in slew, local assist phase and
earlier input history.

The screening adds a sensitivity allowance to the measured reset time.
It sums the largest absolute fitted-to-full trigger spacing discrepancy
in the probe runs, twice the largest probe-to-full half-supply crossing
error and the two maximum timesteps of 5 and 1 ps. It rounds the sum
up to a whole picosecond. This allowance measures the discrepancies
in the sample. It gives no bound on unobserved transitions or process
variation.

Here the largest spacing discrepancy is 26.075 ps and the allowance
is 35 ps. The [screening results](screening.json) keep the original
970,001 recovery warnings. Each row below compares the entire set
using a different matching rule.

| Match | No measurement | Fitted spacing exceeds measured reset by 0 to 35 ps | Exceeds by more than 35 ps |
| --- | ---: | ---: | ---: |
| Same gate and transition | 942,599 | 4,209 | 23,193 |
| Same driver and load types and transition | 596,370 | 22,003 | 351,628 |

No matched warning has a fitted spacing below its measured reset time.
The smallest difference is 7.461 ps at gate 1664 on launch 8756.
The most severe warning without an exact gate match occurs at buffer
1770 on launch 3954. Those two cases give concrete targets for further
transistor checks. The fraction with no matching observation prevents
using the two bursts to clear the 400 ps timing warning.

## Reproduce

From `wave-physical`, first generate the [450 ps and centered 460 ps
tile transients](../rates/README.md). Run the probe on one CPU, then
recheck the samples before archiving.

```sh
python3 -B surfing/optimized/recovery/study.py --run
python3 -B surfing/optimized/recovery/study.py --capture
python3 -B surfing/optimized/recovery/study.py
```

Build files stay under `build/surfing/optimized/recovery/`.
The last command checks the archived stimuli and timing budgets
without running ngspice.

For the 400 ps tests, generate both [centered transients](../rates/README.md#reproduce)
including the directed run, then use the same working directory.

```sh
python3 -B surfing/optimized/recovery/cone.py --run
python3 -B surfing/optimized/recovery/cone.py --capture
python3 -B surfing/optimized/recovery/cone.py
```

The warning comparison uses NumPy and the
[native replay library](../../../../wave-eda/surfing/native/README.md).
After generating both centered 400 ps transients and the nominal
fitted replay, run `python3 -B surfing/optimized/recovery/screening.py --capture`
to regenerate the comparison. Omit `--capture` for the offline check.
