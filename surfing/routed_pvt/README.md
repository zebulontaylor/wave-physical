# Timing the coupled TX2 tile across corners

The [original route](../compact_route/cut2_tx2.json) and the
[guide repair](../compact_repairs/README.md) use the same cell placements.
Each tile run sends the same six 64-bit words through 128 two-pair launchers,
four timing spines and 40 asynchronous receivers. The clock and data
have 30 ps ramps. Input changes are centered 70 ps after the root rise.
The only parasitic differences between the two layouts are in the
routing. Each route uses its own SPEF with explicit inter-net coupling.
The 1,660 cells occupy 52,830.6688 µm² on either route. The settings
below cover these six launches. A [longer stress case](../compact_rc/README.md#check-the-stress-case-that-fails-at-640-ps)
leaves `n331` above 10% at 640 ps even when all reads pass.

## Fixed reads

All times below are in ps. One read delay applies to every launch and
all 40 outputs. The checks include samples 20 ps earlier and later.
Lead is the minimum time from the last new transmitter rise to the first
old result reaching a receiver at half supply. The last new input must
also precede the first old result at the driving gate. These comparisons
establish complete input overlap. Some first-level products arrive later.

| Route and condition | Period | Read | Common Q interval | Before / after | Lead |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Original TT](../compact_rc/evidence/tile680_coupled.json) | 680 | 1,950 | 1,892.5–2,007.5 | 57.5 / 57.5 | 40.752 |
| [Original TT with threshold split](split.json) | 680 | 1,950 | 1,902.5–2,002.5 | 47.5 / 52.5 | 38.454 |
| [Original FF after clear](ff.json) | 450 | 1,250 | 1,195.5–1,297.5 | 54.5 / 47.5 | 13.431 |
| [Original SS, centered](ss.json) | 2,160 | 6,170 | 6,103.641–6,233.640 | 66.359 / 63.640 | 31.703 |
| [Repaired TT](../compact_rc/evidence/guide640_coupled.json) | 640 | 1,920 | 1,882.5–1,967.5 | 37.5 / 47.5 | 110.156 |
| [Repaired TT with threshold split](guide_split.json) | 640 | 1,920 | 1,897.5–1,967.5 | 22.5 / 47.5 | 107.887 |
| [Repaired TT with reversed split](guide_reverse.json) | 640 | 1,920 | 1,882.5–1,967.5 | 37.5 / 47.5 | 112.482 |
| [Repaired TT with faster clock and slower logic](guide_fast_clock.json) | 640 | 1,920 | 1,872.5–1,952.5 | 47.5 / 32.5 | 95.664 |
| [Repaired FF after clear](guide_ff.json) | 430 | 1,230 | 1,192.5–1,279.5 | 37.5 / 49.5 | 52.779 |
| [Repaired SS](guide_ss.json) | 2,160 | 6,140 | 6,051.535–6,233.536 | 88.465 / 93.536 | 147.246 |

At FF, 1.95 V and −40 °C, both routes passed the 1,240 ps read with
20 ps guards. At their respective periods, the common interval for
guarded read centers is **1,215.5–1,259.5 ps**.

At SS, 1.40 V and −40 °C, the original route's preselected 6,120 ps
read got all 240 bits right. Its early check found bit 18 unsettled
on launch five. The archive retains this failure. Centering the read
on the measured interval and rounding to 10 ps gave 6,170 ps. All
three samples then passed on that same burst. Both layouts at SS
passed at 6,150, 6,170 and 6,190 ps. Their common interval with the
20 ps guard is **6,123.641–6,213.536 ps**.

## Threshold offsets at TT

The TT experiments use 1.80 V and 25 °C. The split adds 25 mV to the
thresholds of 3,032 operand-driven NMOS devices in the first logical
row and subtracts 25 mV from 3,032 in the second. The [runner](run.py)
uses the [row cones](../lean_ocv/offsets.py) and reads the transistor
names from the [generated cells](../autocell/tight.spice). It checks
every simulator readback. In the row splits, timing devices, relays
and precharge devices keep their nominal thresholds. These offsets
exercise particular timing differences and supply no yield estimate.

With the split, all 256 new products on the repaired tile rose at
least 5.881 ps before the first old result at a receiver. The weakest
assist pulse reached 1.63063 V on `f1030`, only 10.63 mV above the 90%
limit. The highest data reset trough was 0.05516 V against the 0.18 V
limit. A 1,930 ps read left 32.5 ps before and 37.5 ps after sampling.
Reversing both signs left at least 7.64 ps of product lead. Both row
splits and the [three nominal bursts](../compact_rc/evidence/guide640_phase.json)
passed guarded reads at 1,920, 1,930 and 1,940 ps.

The differential case raises all 6,064 evaluation NMOS thresholds by
25 mV. It lowers the threshold magnitudes of both transistors in every
inverter on the four timing spines. Each spine has 14 pairs. The 112
NMOS devices use `delvto=-0.025` and the 112 PMOS devices use
`delvto=0.025`. The clock branches, transmitters and receivers keep
their nominal device models.

The slowest new product arrived 5.33 ps after the first old receiver
input in the worst handoff. All transmitters still beat that input.
All pulses passed and the highest data reset trough was 0.03449 V.
A read at 1,940 ps missed the late guard because `q30` was between
thresholds 1,960 ps after the third launch. The common interval for
guarded centers across the three nominal bursts, both splits and this
case was **1,917.5–1,932.5 ps**. The 1,920 and 1,930 ps reads passed
all six bursts. This interval excludes the stress case with the
`n331` recovery failure.

## Pulse and startup checks

Each [pulse audit](../extracted/check.py) follows 1,224 driver pairs,
2,136 receiving gate input pairs, 40 receiver input pairs, 1,096 timing
inputs and 48 taps. The active rail must reach 90% of supply and both
rails must return together below 10% before the next event. The
[launch check](../compact_wire/measure.py) compares actual D at each
launcher to the 10% clock crossings there. Both margins must be positive.
Clock and operand sources are ideal at the boundary. The ±20 ps read
check applies to the stored Q values.

The [automatic FF initialization](ff_auto.json) reported a dynamic
gmin failure before true gmin stepping converged. The log warning keeps
this result outside the clean passes despite passing the electrical
checks. The 1,250 ps read had 54.5 ps before and 47.5 ps after.

The FF power-up tests ramp VDD and clear from zero to 1.95 V in 900 ps
at −40 °C. The source holds clear high to 1,600 ps and places the first
clock edge at 1,700 ps. The startup checks retain the original waveform
and count excursions as the supply rises. Internal pulses before clear
release would fail a count starting at power-on. The burst audit starts
at 1,500 ps. It requires all 8,161 non-clear voltage traces below 10%
from then until the first clock ramp and every clear sink above 90%
until the source begins releasing clear. Each receiver must see clear
below 10% before the first active result arrives. The burst energy
excludes the supply ramp.

During power-up, both routes saw four receiver inputs cross half the
final supply. The driver and assist columns count rails that crossed
this threshold. The quiet peak covers every signal except clear.

| Route | Drivers | Assists | Peak Q (V) | Quiet peak (V) | Last clear below 10% (ps) | First active RX (ps) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Original | 58 | 44 | 0.220794 | 0.017668 | 1,773.651 | 2,445.918 |
| Repaired | 61 | 36 | 0.214026 | 0.014264 | 1,772.929 | 2,445.294 |

Launch setup at the 10% crossing was only 9.572 ps on the original
and 9.48 ps on the repaired route. The stored-output guard does not
apply to launch setup.

## Pad-free folded dot

The [smaller dot](../folded_rc/README.md) uses 32 transmitters and ten
receivers. The [FF burst](folded_dot_ff.json) passed at 460 ps with
a 1,250 ±20 ps read. Its Q band spans 1,144.5–1,331.5 ps. All new TX
pulses rose at least 52.224 ps before the first old receiver pulse.
During the same FF startup sequence, two data drivers crossed half
supply and no receiver input did. Q peaked at 0.282661 V under clear.

At SS, both bursts lost internal pulses. Changing the read cannot fix
missing receiver events. Both use the same 13,134 instance and RC cards
as the FF test. The only change between the SS decks is the falling
edge of each root pulse. Each runs at 2,160 ps with the 70 ps data
offset and samples at 6,050, 6,070 and 6,090 ps.

| Root high | Minimum assist (V) | RX pulses out of 60 | Bad bits at each sample |
| --- | ---: | ---: | ---: |
| [1,080 ps](folded_dot_ss.json) | 1.35079 | 51 | 11 |
| [1,350 ps](folded_dot_duty.json) | 1.24907 | 39 | 13 |

At half duty `n216` first peaked at 1.20588 V against a 1.26 V limit.
At 62.5% duty eight assist pins missed the same limit. The
[tap logic](../pulses/chain.py) combines a rising clock with a delayed
inverted clock. A longer high phase shortens the recovery interval
that prepares the next pulse. The [compiler screen](../compile/duty.py)
flags both SS settings as uncertain using its pre-route training
measurements. The 1,080 and 810 ps low phases are shorter than the
1,101.781 ps longest reference tap. The screen cannot predict which
arithmetic rails will lose pulses.

## Reproduce

From `wave-physical`, prepare the [ngspice models](../README.md#reproduce)
and the selected [TX2 or repaired route](../compact_repairs/README.md#reproduce-the-comparison)
or [folded route](../folded_rc/README.md).
Use a new scratch directory. The first command below simulates the
repaired FF tile. The second checks its saved deck and measures the
same waveform again. Each writes `results.json` and `summary.json`
inside the case directory.

```sh
scratch=$(mktemp -d)
nice -n 12 python3 -B surfing/routed_pvt/run.py guide_ff --scratch "$scratch" --simulate
nice -n 12 python3 -B surfing/routed_pvt/run.py guide_ff --scratch "$scratch"
python3 -B -m unittest discover -s surfing/routed_pvt
```

Use the evidence filename without `.json` for another case. A failed
check returns 1, including `ff_auto` and `ss`. Use `--save` instead
of `--simulate` to replace the archived evidence only when a fresh
measurement matches the scratch summary. The tests use the archived
measurements and need neither a simulator nor a build directory.
