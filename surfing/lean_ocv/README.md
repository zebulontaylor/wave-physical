# Local threshold offsets in the smaller surfing tile

**The [inset tail3 tile at 480 ps](tt480_tail3_w095.json) passed nominal
and ±25 mV row-split bursts at a 1,540 ps read.** Both `cut2` layouts tested
at 480 ps with 1.15 µm timing inverters lost data pulses under the same split.

The [connected experiment](run.py) applies the same six 64-bit operands to
the [cut2 and tail3 tiles](../lean/connected.py) with and without a threshold offset
at TT, 1.80 V and 25 °C. Each layout uses data cells with extracted
internal capacitances, schematic timing and I/O circuits, estimated
interconnect loads and ideal supplies. A held input that changes
takes 30 ps to switch, centered 70 ps after the root clock rises.

The [offsets](offsets.py) follow the [earlier tile experiment](../tile/README.md).
Trace back from each row's 20 result bits to identify the evaluation NMOS
devices driven by operand rails in AND, XOR, majority and three-input XOR
cells. Row 0 gets +25 mV on 3,032 devices and row 1 gets −25 mV on 3,032.
The simulator reads back every BSIM4 `delvto` before the transient.
Relays, recharge and boost devices, drivers, timing circuits and storage
retain their nominal parameters. The rows are logical groups. This single
pattern does not model a measured process distribution or establish yield.

## Test the restored output relays

The [tail3 circuit](../lean/relays.py) adds 16 output relays to `cut2`
and uses the 0.95 µm post-launch timing inverters. All 7,440 data pulses,
6,288 timing leaf pulses and 240 receiver bits passed in each six-word
run at its selected read (1,540, 1,520 and 1,500 ps for launch intervals
of 480, 460 and 440 ps, respectively).
The last new transmitter rose before the first old output at all five
launch boundaries. The smallest lead fell from 209.251 ps to 202.400 ps
under the split at 480 ps. The minimum overlap of enabled data with its
assist fell from 100.616 to 90.968 ps.

Each entry below gives the stable time before and after the indicated
read, in ps. All read positions on a given row use the same waveform.

| Period (ps) | Thresholds | Q interval (ps) | Read at 1,500 | Read at 1,538 | Read at 1,540 |
| ---: | --- | ---: | ---: | ---: | ---: |
| [480](tt480_tail3_w095.json) | Nominal | 1,437.5–1,582.5 | 62.5 / 82.5 | 100.5 / 44.5 | 102.5 / 42.5 |
| 480 | Split | 1,452.5–1,582.5 | 47.5 / 82.5 | 85.5 / 44.5 | 87.5 / 42.5 |
| [460](tt460_tail3_w095.json) | Nominal | 1,437.5–1,562.5 | 62.5 / 62.5 | 100.5 / 24.5 | 102.5 / 22.5 |
| 460 | Split | 1,457.5–1,562.5 | 42.5 / 62.5 | 80.5 / 24.5 | 82.5 / 22.5 |
| [440](tt440_tail3_w095.json) | Nominal | 1,437.5–1,547.5 | 62.5 / 47.5 | 100.5 / 9.5 | 102.5 / 7.5 |
| 440 | Split | 1,462.5–1,542.5 | 37.5 / 42.5 | 75.5 / 4.5 | 77.5 / 2.5 |

At 480 ps spacing, both runs allow reads from 1,472.5 to 1,562.5 ps
with a 20 ps guard on each side. At three periods (1,440 ps), nominal
thresholds left 2.5 ps before the read and the split left three unsettled
bits. These measurements use the loaded asynchronous receiver outputs.
They exclude a sampling flop and a physical phase generator.

The separate [eight-word holdout](../../../wave-eda/surfing/inset/tail480_witness.json)
on the same 480 ps circuit at nominal thresholds had a measured Q
interval of 1,495–1,587.5 ps. At 1,500 ps all 320 observed bits were
correct, but only 5 ps elapsed between the latest settling time and the
read. Intersecting the holdout with both six-word runs gives
1,495–1,582.5 ps, or **1,515–1,562.5 ps after the 20 ps guard**.
Across the three waveforms a 1,538 ps read leaves at least 43 and 44.5 ps
on either side. A 1,540 ps read leaves at least 45 and 42.5 ps.

At 460 ps spacing, reading at 1,520 ps left 82.5 / 42.5 ps at nominal
thresholds and 62.5 / 42.5 ps under the split. The split maintained
222.465 ps of lead from the last new transmitter to the first old output.
The [eight-word holdout](../../../wave-eda/surfing/inset/tail460_witness.json)
returned all 320 bits at 1,520 ps, with only 7.5 ps before the read.
All three waveforms share a guarded Q interval of 1,532.5–1,542.5 ps.
The holdout still fails because 17 relay resets missed the 10% threshold.

At 440 ps spacing the six-word runs share a guarded read range of
1,482.5–1,522.5 ps. The split left only 4.5 ps after the 1,538 ps read
and 2.5 ps after the 1,540 ps read. The smallest timing leaf peak was
1.62080 V at nominal thresholds and 1.62261 V under the split.
The [same eight holdout inputs](../../../wave-eda/surfing/inset/tail440_witness.json)
failed even at nominal thresholds. A pulse on `t1231` reached only
1.335 V against the 1.62 V minimum. Relays missed 24 resets and majority
gates missed four. No read position clears the 20 ps guard across those
eight words.

## Recover the late carry

The [520 ps cut2 case](tt_w095.json) uses [narrower timing inverters](../lean_pvt/README.md)
after the launch stages. The 96 inverters change from 1.15 to 0.95 µm
NMOS width without changing their footprints. The cell estimate stays
at 54,031 µm² including the boundary allowance. The longer spacing
and the width change were tested together.

| Inset, 520 ps spacing | Nominal | Row split |
| --- | ---: | ---: |
| Minimum overlap of enabled data with its local assist | 116.9 ps | 108.1 ps |
| Minimum active data peak | 1.821 V | 1.814 V |
| Minimum timing leaf peak | 1.730 V | 1.719 V |
| Shared Q interval after launch | 1,432.5–1,552.5 ps | 1,452.5–1,552.5 ps |
| Margin before / after a 1,510 ps read | 77.5 / 42.5 ps | 57.5 / 42.5 ps |

All 7,344 data pulses, 6,192 timing leaf pulses and 240 stored-bit
checks passed in each run. The split delayed all 120 output rises in
row 0 by 1.2–21.7 ps and advanced all 120 in row 1 by 1.0–16.3 ps.
The common read range across both runs is **1,472.5–1,532.5 ps**
after reserving 20 ps on each side. At exactly three periods
(1,560 ps), four bits were unsettled in each run.

With the split, the all-ones carry into gate 1201 overlapped the
other two high operands and the assist for 149.1 ps. The output
peaked at 1.873 V. Gates 1205 and 1217 also regained full pulses
on the two other transitions lost at 480 ps.

## When the wave misses the assist in cut2

At 480 ps spacing, the [inset cut2 tile](inset_gds.json) produced all 7,344
expected data events at nominal thresholds. With the split, six pulses
crossed half supply but missed 1.62 V. Three more never crossed half supply.
All 6,192 timing pulses at the leaves still reached 1.62 V and reset
below 0.18 V. The 164 input ramps cleared the preceding and following
10% transmitter pulse edges by at least 153.96 and 79.86 ps, respectively.

In row 0, the largest data delay increase grew from 1.4 ps at level 1
to 50.0 ps at level 9. The corresponding local timing edges moved by
less than 0.4 ps. The stage comparisons in `split_minus_nominal` pair
ordered half-supply crossings only on gates with matching rail sequences.
The excluded gate IDs record where that comparison breaks down.
Crossings are interpolated between samples at most 5 ps apart.

The second launch multiplies four pairs of fifteens in each dot product.
At XOR3 gate 1201, which drives bit 7, the last high input arrived
47.7 ps later in the stressed run. The overlap of all three high inputs
fell from 127.2 to 78.3 ps. Their overlap with the assist shrank from
72.6 to 25.0 ps. In the half period after the last input arrived,
`t1201` peaked at just 0.112 V, down from 1.760 V. Gate 1205 lost
the same bit in the next dot. Gate 1217 lost the false pulse for bit 8
on launch index 4.

## Separate voltage margins from capture timing

The receiver checks compare 40 stored bits on each of six launches with
the arithmetic reference. The interval for each pin intersects all six
sampled stretches within 10% of the expected rail, relative to each root
rise. A common read needs at least 20 ps on either side. The guard
excludes the setup, hold and clock insertion delays of a physical
sampling flop.

At nominal thresholds the inset tile's shared interval was
1,467.5–1,492.5 ps, which leaves only 12.5 ps on either side at
1,480 ps. Reading at 1,440 ps left four bits unsettled. At 1,460 ps
one was still unsettled. With the row split, all three reads had
five wrong bits and one unsettled bit.

One diagnostic reads bits 0–6 in each dot at 1,440 ps and bits 7–9
at 1,560 ps. On the nominal inset tile, the first group had
152.5/52.5 ps before/after spacing and the second had 92.5/112.5 ps.
With the split, the first group still cleared the guard, but
`q7`, `q8`, `q9` and `q17` failed in the second group. Shifting the
sample time cannot restore a missing data pulse. This schedule uses
observations of the same trace, with no added clock or receiver circuit.

## Compare two layouts at the same spacing

The [strong layout](strong_gds.json) met the common read requirement
at 1,460 ps before the split. Its nominal Q window was 1,432.5–1,487.5 ps.
Under the split, bit 7 lost its pulse in both dots in row 0. On the
all-ones launch the overlap with the assist at gate 1201 fell from
81.3 to 36.6 ps, and the output peak fell from 1.803 to 0.296 V.
The staggered read still failed on `q7`, `q8` and `q17`.

| Layout at 480 ps | Thresholds | Weak pulses | Missing pulses | Wrong / unsettled Q bits at 1,460 ps |
| --- | --- | ---: | ---: | ---: |
| Inset | Nominal | 0 | 0 | 0 / 1 |
| Inset | Split | 6 | 3 | 5 / 1 |
| Strong | Nominal | 0 | 0 | 0 / 0 |
| Strong | Split | 3 | 2 | 4 / 3 |

Each row covers 240 stored-bit observations. Wrong bits are at the
opposite rail. Unsettled bits lack two samples in the same 10% band
bracketing the read. The [area estimate](../area/dense.json) including
the boundary allowance rises from 54,031 µm² for inset to 61,298 µm² for
strong. Neither 480 ps `cut2` version survives this offset pattern.

## Isolate the effect of timing assistance

The [gate screen](screen.json) drives each extracted inset arithmetic cell into
11 fF per rail at 480 ps spacing. The sequence covers all 16 ordered input
transitions for a two-input gate or all 64 for a three-input gate, including
repeats. The input pulses last 180 ps and the assist lasts 244 ps. The
assisted cases align the pulses, move the assist 30 ps earlier or later,
or advance one operand by 30 ps in rotation. A final assist without data
checks for an extra pulse.

All 48 assisted combinations passed at 0, −25 and +25 mV. The largest
absolute shift of a matched output rise from nominal was 2.46 ps on a
three-input XOR with one operand early. Seven of 12 controls with `fast`
grounded passed. The table compares minimum active peaks at aligned inputs.
Each peak must reach 1.62 V. The checker also verifies pulse sequence,
the quiet rail, reset below 0.18 V between pulses and precharge.

| Gate | Assisted, nominal | Assisted, +25 mV | Grounded, nominal | Grounded, +25 mV |
| --- | ---: | ---: | ---: | ---: |
| AND | 1.864 V | 1.864 V | 1.659 V | 1.627 V |
| XOR | 1.865 V | 1.866 V | 1.644 V | 1.608 V |
| Majority | 1.865 V | 1.865 V | 1.630 V | 1.585 V |
| Three-input XOR | 1.865 V | 1.864 V | 47 of 65 pulses | 0 of 65 pulses |

At −25 mV the grounded three-input XOR produced all 65 pulses but the
weakest peaked at 0.968 V. These controls use ideal input pulses. They
isolate gate behavior and leave the full tile's timing network intact.

## Reproduce

From `wave-physical`, run the offline checks with Python 3.10+.

```sh
python3 -B -m unittest discover -s surfing/lean_ocv
```

For new transients use ngspice 45.2 with KLU and the
[pinned SKY130 models](../README.md#reproduce).

```sh
nice -n 6 python3 -B surfing/lean_ocv/screen.py inset_gds
nice -n 6 python3 -B surfing/lean_ocv/run.py inset_gds
nice -n 6 python3 -B surfing/lean_ocv/run.py strong_gds
nice -n 6 python3 -B surfing/lean_ocv/run.py tt_w095
cmp surfing/lean_ocv/screen.json build/surfing/lean_ocv/inset_gds/screen.json
for case in inset_gds strong_gds tt_w095; do
  cmp surfing/lean_ocv/$case.json build/surfing/lean_ocv/$case/results.json
done
```

To compare the restored relays with the [nominal tile](../lean/README.md),
reuse its 480 ps waveform and run the split on the same circuit.
Replace `480` with `460` or `440` in both commands to check tighter spacing.

```sh
nice -n 10 python3 -B surfing/lean_ocv/run.py tt480_tail3_w095 \
  --nominal build/surfing/lean/tail3_w095_inset_gds_tt_480_d70
cmp surfing/lean_ocv/tt480_tail3_w095.json build/surfing/lean_ocv/tt480_tail3_w095/results.json
```

Omit `--nominal` to simulate both waveforms. The tile command writes
the comparison and exits 1 if either run fails. For `tail3`, it also
requires the last new transmitter to lead the first old output.
Expect exit 1 for `inset_gds` and `strong_gds` and exit 0 for `tt_w095`.
Pass `--nominal build/surfing/lean/cut2_inset_gds_tt_480_d70` to the
`inset_gds` command to reuse the original deck, includes, log and raw
samples after verification. For `strong_gds`, use
`build/surfing/lean/cut2_strong_gds_tt_480_d70`. For `tt_w095`, use
`build/surfing/lean_pvt/tt_w095`. Add `--review` to remeasure both
saved tile traces. The gate screen
reuses its working directory and keeps measurements and hashes for each case.
A different simulator build can change binary sample hashes.
