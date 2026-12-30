# Stress a frozen coupled surfing circuit

Use `python3 -B -m surfing.compile_ocv` from `wave-physical` to test a
[compiled](../compile/) burst under fixed local device variation. Supply
the original leveled graph, [route directory](../compile_route/) and
a coupled simulation report with a fixed read. The command checks the
nominal deck and model hashes before changing any devices. It leaves
the SPEF coupling, extracted cell capacitances, input vectors, period,
clock width, phase, read and simulation step at their frozen values.

For the [automatically selected TT adder](../compile/ROUTES.md#select-a-clock-on-the-fixed-hardware),
the archived report supplies both packed inputs and expected outputs.
The compiler checks the expected outputs against the graph before
simulation. Use a fresh scratch directory for each experiment.

```sh
src=../wave-eda/build/surf_lower
route=build/surfing/compile_route/add8_wave
out=$(mktemp -d)
python3 -B -m surfing.compile_ocv "$src/add8_wave.json" \
  --route "$route" --frozen surfing/compile/evidence/automatic/add8_wave_tt/holdout.json \
  --seeds 1 --split-mv 0 --out "$out/automatic"
```

The [680 ps automatic selection](automatic.json) passed seed 1 using
the frozen 340 ps high and 1,615 ps read. Its weakest timing pulse
reached 1.73586 V. All 54 Q bits matched with at least 172.5 ps stable
before and 192.5 ps after the read.

For a [power sweep](../power_opt/), pass the original holdout hex file
as well. The runner checks the training decision and disjoint words,
then pairs the default and selected widths on the same device samples.
Expect exit code 1 for the rejected default width below.

```sh
python3 -B -m surfing.compile_ocv "$src/add8_wave.json" "$src/add8_wave_holdout.hex" \
  --route "$route" --frozen surfing/power_opt/route.json \
  --seeds 1 2 --split-mv 25 --out "$out/power"
```

Each case keeps `run.sp`, `run.log`, `trace.raw`, `readback.txt`,
`results.json` and `diagnostics.json`. Repeat the command with
`--measure-only` to probe the model bins and recheck existing transients.
The command checks nominal and varied results separately for each
width. A failed electrical check leaves the other runs enabled and
returns exit code 1 after writing `summary.json`. An invalid input or
simulator error returns 2. A failed nominal report always vetoes that
width, even if the local samples pass. To check the archived summaries
offline, run `python3 -B -m unittest discover -s surfing/compile_ocv`.

## Device variation

- `--seeds` names samples from the [PM3 mismatch equations](../local_ocv/README.md#device-model).
  Seed 0 sets all random terms to zero. Positive seeds choose independent
  per-device and per-parameter draws, fixed across the entire burst.
- `--split-mv 25` adds two deterministic cases with mismatch disabled.
  In `d25`, transmitter, arithmetic and receiver NMOS models get
  +25 mV on `vth0`, and PMOS models get −25 mV. Every timing inverter
  and tap gets the opposite shifts. In `t25`, all signs reverse.
  These are additive offsets to the fitted parameters, some of which
  are negative even for NMOS. The 50 mV separation between the two
  groups is a sensitivity test. It has no assigned probability.
  Set `--split-mv 0` to skip it. Use `--seeds --split-mv 25` for just
  the two deterministic cases.

The [checker](../compile/check.py) compares dual-rail polarity with the
leveled graph at drivers, gate inputs and receivers. It requires full
pulses, a return below 10% supply between words, positive input overlap
and gap, correct phase, valid held inputs, and stable Q at the fixed
read and both 20 ps guards. In the summary, each `quality` array records
observed and expected rises, incomplete groups, lowest peak in volts and
highest reset level in volts. Held-input runs also report the shortest
sampled simultaneous low time in `joint_low_ps`.

## Which clock passed on the routed adder?

At TT, 1.8 V and 25 °C, the [power sweep](../power_opt/route.json)
chose a 265 ps high pulse on training words. A 250 ps pulse already
failed eight timing checks there. The [paired measurements](power.json)
reuse the original six held-out words at 720 ps per launch, with data
offset +70 ps and read delay 1,653.75 ±20 ps. Both widths drive the
same 238 cells and 2,146 coupling capacitors. Each pair shares 2,345
device cards and verifies the same 7,973 parameter values in ngspice.

Each entry below gives **360 ps high → 265 ps high**. Peak is the smallest
pulse peak among 159 timing leaves. Reset is the highest
inter-word minimum across 188 gate input pairs, taking the higher of
the two rail voltages at each sample. Lower reset is better.

| Case | Verdict | Peak (V) | Reset (mV) | Occupied-cycle energy (pJ) |
| --- | --- | ---: | ---: | ---: |
| Seed 1 | Pass → pass | 1.74504 → 1.63670 | 79.27 → 10.39 | 38.894 → 35.258 |
| Seed 2 | Pass → pass | 1.75983 → 1.66892 | 91.83 → 13.78 | 39.593 → 35.679 |
| Data +25 mV | Pass → pass | 1.75628 → 1.67663 | 16.38 → 11.17 | 36.561 → 33.663 |
| Timing +25 mV | **Fail** → pass | 1.75068 → 1.64574 | 261.12 → 12.74 | rejected → 37.633 |

In the last row at 360 ps high, `t67/n67` and their input pair at gate
90 failed to reset between the first two words. Despite 103.602 ps
between half-supply crossings, the two rails at the gate input never
dropped below 180 mV together. All 54 Q bits still matched and were
stable at least 241.25 ps before and 173.75 ps after the read.
Moving the root fall 95 ps earlier restored 80 ps of simultaneous
low time there, without changing the
launch rate or the layout. The tradeoff is a lower assist peak. Seed 1
cleared 1.62 V by only 16.70 mV at `f48`.

On the three pairs that passed at both widths, the shorter pulse saved
7.92–9.89% of occupied-cycle energy. The [supply integration](../power_opt/clock.py)
covers three cycles beginning at the fourth root rise and excludes the
ideal input and clock drivers. `energy_pj` includes startup and drain for
all six words. These runs use held inputs and ideal root drive. A
[registered interface](../compile_io/) changes both loading and power.

Each 5 ps maximum-step transient used about 26 MiB of scratch and
56–83 seconds on one ngspice 45.2 KLU worker. Two mismatch draws and
two deterministic shifts test specific sensitivities. They don't
estimate yield or cover arbitrary spatial correlation, supply droop,
clock jitter or global process variation.

## Replay a registered interface

Use a coupled [compile_io](../compile_io/) `results.json` for
`--frozen`. It supplies the useful words, drain clocks, common
capture index and read delay. If you supply a hex file, include only
the useful words. For schedules chosen with `--balance`, retain that
flag here to require two simulation steps of remaining latch and
transmitter margin. This flag only checks the frozen setting.

```sh
python3 -B -m surfing.compile_ocv "$src/small_hd_wave.json" \
  --route build/surfing/compile_io/small_hd_wave \
  --frozen surfing/compile_io/evidence/routed-small_hd-balanced/holdout/results.json \
  --balance --seeds 1 --split-mv 25 --out "$out/registered"
```

The [registered adapter](registered.py) uses the original 80 ps ramps,
6 fF output loads and [HD cell translations](../reference/hd.py),
including the pass-device approximation in the latch and flop.
The sampler uses the [pinned high-threshold PMOS cards](../reference/models.sha256)
for HD PMOS devices, labeled `h` in the bin counts. Each HVT device
uses its selected bin's own `vth0`, `toxe`, `voff` and `nfactor`
mismatch expressions. The deterministic split assigns latches, flops,
external data inverters and data drivers to the data group. Buffers
and inverters distributing clock to latches, spines and flops belong
to the timing group.

The [registered checker](../compile_io/check.py) uses the actual latch,
transmitter and flop pins. It applies [slew-dependent timing limits](../registered_pvt/)
and checks every registered output at the read and its ±20 ps guards.
`q_margin_ps` measures the interval around this read at the output ports.
The asynchronous receiver read contributes no acceptance credit.

The [balanced Hamming holdout](registered.json) applies eight useful
words and three drain clocks at TT. The period is 650 ps, the high time
325 ps and the data offset −185 ps. The flops use capture index 2 and
the read is 812 ps after the capture root. Across 196 cells the test
checks 11,794 parameter readbacks on 3,392 devices, including 1,134
HD high-threshold PMOS devices. Each case took 150–154 s on one KLU
worker and about 31 MiB of scratch.

| Case | Transmitter lead / trail margin (ps) | Flop setup / hold margin (ps) | Passes 10 ps input reserve |
| --- | ---: | ---: | --- |
| [Nominal](../compile_io/evidence/routed-small_hd-balanced/holdout/results.json) | 41.207 / 44.742 | 241.466 / 16.571 | Yes |
| [Seed 1](pins/mm1.json) | 35.494 / 35.675 | 238.138 / 25.919 | Yes |
| [Data +25 mV](pins/d25.json) | 9.130 / 87.094 | 233.905 / 19.139 | No |
| [Timing +25 mV](pins/t25.json) | 70.411 / 6.113 | 249.544 / 18.528 | No |

All three varied runs pass the electrical checks and return all 64
useful bits at all three read times. The command still returns 1.
Transmitter 21 on launch 1 misses the lead reserve with the data shift.
Transmitter 6 on launch 0 misses the trail reserve with the timing shift.
The shortfalls of 0.870 and 3.887 ps are smaller than the 5 ps maximum
step, so they identify limited margin without establishing a bit error.

The [phase projection](../compile_io/schedule.py) adds one ps of trail
for each ps of lead given up. At this period the two limiting margins
sum to 15.243 ps. The projection needs 20 ps to meet both reserves.
A common phase change alone cannot recover the difference in that
model. Check both signs on training data when choosing the period
and clock width. The measurements above retain the original holdout
settings.
