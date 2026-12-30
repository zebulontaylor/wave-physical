# Choose pulse drive from routed wire loads

The [weak library](weak.spice) and a [larger XOR3](drive.spice) cut
supply energy by **28.3%** on a six-word carry test at TT with 680 ps
between launches. The [folded dot](../folded_rc/README.md) used
70.029 pJ per launch. The [replacement](evidence/drive_carry.json)
used 50.213 pJ. Both return ten correct bits at the
[2,000 ±20 ps read](../rc_crosscheck/tt680/shared.json) on all six
words. These are extracted cell models on the original coupled
signal wires. The external clock, reset and held data use ideal sources.
This test excludes register banks and their clock loads.

The [standard burst](evidence/drive_standard.json) uses 50.416 pJ per
launch, down 28.1% from the [original 70.122 pJ](../folded_rc/evidence/routed_tt680.json).
Trimming the [relay and AND alone](../relay_trim/README.md) gives
55.258 pJ. Every new transmitter pulse leads the earliest previous result
at a receiver input by at least 110.017 ps on the standard and carry
bursts. One new partial product trails that result by 3.571 ps in the
standard run, less than the 5 ps maximum timestep.

## Select cells

When `fast` rises, the PMOS devices release the dynamic nodes. An NMOS
on each output then supplies a small upward bias. On the unselected
rail this [draws current against the inverter](../relay_trim/README.md#where-the-energy-goes).
The weak library keeps both precharge devices at 1.20 µm. Buffers and
AND gates use the [smaller cells](../relay_trim/relay_and.spice)
without bias. Majority and parity gates reduce bias width from 0.80 to
0.45 µm. Their output inverter retains a 2.00 µm PMOS and reduces its
NMOS from 1.00 to 0.75 µm, which lets the selected pulse stay high longer.

For each `sxor3`, sum ground capacitance and full incident coupling along
each output wire separately. If either rail exceeds **20 fF**, use
`sxor3_drive`. This master keeps the 0.45 µm bias and the same
evaluation network. Its output inverter has a 1.00 µm NMOS and two
1.40 µm PMOS fingers. The load test excludes the cell's own parasitics
and the receiving transistors. SPICE includes both.

From `wave-physical`, ask for a master map for a new placement.

```sh
python3 -BS surfing/boost_power/loads.py build/surfing/compact_route/dot4_folded
```

The [planner](loads.py) checks the hashes of `graph.json` and `rc.json`
in a completed route. On this dot it picks one of 54 XOR3s, `xg216`,
at 29.099 and 32.805 fF. The next highest load is 17.558 fF. This gap
and the failing development burst motivated the threshold. No result
establishes a universal load limit. The [local replay](#local-drive-and-threshold-checks)
also tests intermediate wire loads.

Use [weak.lef](weak.lef) for the arithmetic masters and
[drive.lef](drive.lef) for the additional master. The strong driver
takes 24 sites instead of 15. With the smaller relays and ANDs, the
387-cell dot would occupy 10,505.0752 µm², down from 10,978.0288 µm².
The generated [weak](weak.json) and [drive](drive.json) views passed
Magic DRC, GDS readback, transistor matching and pin access. KLayout
checked the two mirrored arrays separately. New locations, pin access
between families, detailed routing and extraction require a fresh
physical run.

The following capacitances come from the extracted wiring inside each
cell. Values are the sum of incident capacitor plates in fF. The
simulator also models MOS gate and junction capacitance.

| XOR3 | at / af | bt / bf | ct / cf | fast | yt / yf |
| --- | ---: | ---: | ---: | ---: | ---: |
| Weak | 1.271 / 1.681 | 1.310 / 1.068 | 0.635 / 0.519 | 1.653 | 1.522 / 2.660 |
| Strong | 1.229 / 1.016 | 1.750 / 0.805 | 0.421 / 0.512 | 2.150 | 1.741 / 1.861 |

## Where the change matters

Two [width-only estimates](cell.py) start with the
[trimmed models](../relay_trim/trimmed.spice), keeping explicit
capacitors and the junction geometry of surviving devices. Removing
all bias, setting the output NMOS to 0.65 µm and the precharge PMOS to
0.95 µm on majority and parity gates [loses pulses](evidence/no_boost_carry.json)
at 41.983 pJ per launch. Keeping 0.45 µm bias on parity alone,
with 0.75 µm output NMOS and 1.20 µm precharge, [misses bit 8](evidence/parity_only_carry.json)
at 45.862 pJ despite complete receiver pulses. Neither setting
qualifies.

With the regenerated weak layouts the [carry burst](evidence/weak_carry.json)
passes at 50.225 pJ. The [eight-word development burst](../rc_crosscheck/challenge.py)
shows why the heavier load needs separate treatment. The [original folded
route](../rc_crosscheck/tt680/challenge_distributed.json) also missed
the 1.62 V peak requirement on this burst.

| TT 680 ps development burst | Weak gates | Weak gates plus selected XOR3 drive |
| --- | ---: | ---: |
| Minimum gate peak | 1.59653 V | 1.67993 V |
| Bit 8 reset width on 511 → 512 | 124.447 ps | 162.676 ps |
| First Q8 fall at half supply | 4,043.834 ps | 3,402.501 ps |
| Common ten-bit Q band | Empty | 1,892.5–2,037.5 ps |
| Supply energy per launch | [50.644 pJ, failed](evidence/weak_challenge.json) | [50.622 pJ, passed](evidence/drive_challenge.json) |

![The pulse at the highest load and its effect on stored Q8](evidence/waveforms.svg)

The two upper plots show the seventh launch. The left pair has the
highest load among unchanged XOR3s. Its traces overlap. On the right,
`n216` crosses the 90% threshold with the larger driver. The lower
plots show the reset during the third launch.

The third root rises at 1,560 ps, so bit 8 must already be low at
3,540 ps. With weak gates throughout, Q8 stays high until the following
word drives another reset. The stronger XOR3 widens the first reset
enough to clear the latch. Its new internal wiring also changes the
load on the preceding logic and timing drivers.

## Independent carry burst

The [reserved sequence](holdout.py) uses seed 890415. Its 16 distinct
halfwords exclude all operands from the standard, carry and development
bursts. The ordered sums are 437, 512, 511, 246, 511, 512, 165 and
182. The same drive rule, placement wires, 680 ps launch period and
2,000 ±20 ps read apply to all eight words.

Both designs pass. Supply energy drops **28.27%** over the burst and
**28.22%** over the five occupied periods. That second measurement
integrates current from the fourth root edge at 2,240 ps through
5,640 ps, one period after the last launch.

| Independent burst | [Original](evidence/folded_holdout.json) | [Selected drive](evidence/drive_holdout.json) |
| --- | ---: | ---: |
| Supply energy per launch (pJ) | 70.437 | 50.527 |
| Energy per occupied period (pJ) | 70.523 | 50.624 |
| Minimum arithmetic peak (V) | 1.62899 | 1.70192 |
| Minimum TX lead (ps) | 116.666 | 111.404 |
| Common Q band (ps) | 1,892.5–2,042.5 | 1,927.5–2,037.5 |

The narrower Q band leaves 17.5 ps of extra hold margin after the
late guard with the replacement cells.

## Local drive and threshold checks

The [local replay](probe.py) drives the two loaded XOR3s above with
the same operand, timing and aggressor voltages as the weak development
run. The 14 resistors, 209 capacitors and four receiving transistor
cells stay connected. The replay uses 160 ideal voltage sources.
For 65 internal wire points it uses the nearest recorded voltage on
the same net, up to 4.618 Ω away. Fifteen coupling capacitors totaling
1.165 fF have no recorded aggressor on their net. Those plates connect
to ground. With 2 ps steps, the weak replay reproduces all 16 original
half-supply rises within 0.383 ps.

Each [case](evidence/probe.json) sets the stated threshold offset on
all ten operand-driven NMOS devices in each test gate. The simulator
reads back all 20 values before the transient. The table shows the
minimum peak across eight pulses in volts. The limit is 1.62 V.

| Maximum rail load | Master | −25 mV | Nominal | +25 mV |
| --- | --- | ---: | ---: | ---: |
| 17.558 fF | Weak | 1.75869 | 1.75811 | 1.75750 |
| 17.558 fF | Strong | 1.78928 | 1.78904 | 1.78879 |
| 32.805 fF | Weak | 1.61090 | 1.59645 | 1.58061 |
| 32.805 fF | Strong | 1.74967 | 1.74121 | 1.73144 |

Both masters pass at the smaller load. At the larger load only the
strong master passes. This replay isolates the two gates. The ideal
boundary voltages exclude upstream response to changed pin loads.
Only the full dot tests capture that response. These local offsets
give no yield estimate.

The [load sweep](evidence/scaled.json) scales all incident wire
capacitors of each test gate by the same factor for both rails until
the larger load reaches 20, 25 or 30 fF. It keeps resistances, fanout
transistors and the original input waveforms. With +25 mV on the
evaluation devices and the weak master in both locations, the
minimum peaks depend on which signals and wires are replayed.

| Replayed pair | 20 fF | 25 fF | 30 fF |
| --- | ---: | ---: | ---: |
| `xg140` | 1.74353 V | 1.71232 V | 1.67697 V |
| `xg216` | 1.73695 V | 1.68086 V | 1.61764 V |

Only `xg216` misses the 1.62 V limit at 30 fF. The conservative
20 fF rule leaves margin in both local tests. Repeat the complete
pulse and receiver checks with new wires and workloads.

## Timing correction

The [early](evidence/drive_early.json) and [late](evidence/drive_late.json)
tests shift the transmitter tap by −20 and +20 ps on the second,
fourth and sixth launches. The rest of the clock spine follows its
original schedule. Both tests pass the 2,000 ±20 ps read. The measured
tap separation is 40.010 ps at the median. The largest separation at
the spine input is 0.006 ps.

| Library | Median of 192 TX shifts (ps) | Median of 30 RX shifts (ps) | Largest RX shift (ps) |
| --- | ---: | ---: | ---: |
| [Original](../relay_trim/evidence/fixed_original_motion.json) | 38.222 | 6.230 | 9.667 |
| Weak with selected drive | 38.270 | 12.091 | 15.833 |

The [checker](check.py) pairs the same selected rail on each launch
and compares absolute shifts at half supply. The smaller cells reduce
the median separation by 68.4% across the dot. The original design
corrects more of the timing error.

## Process corners

The [fast corner](evidence/drive_ff.json) passes at 1.95 V and
−40 °C with 460 ps between launches and a 1,250 ±20 ps read. The
common Q band is 1,153.5–1,328.5 ps. Minimum TX lead is 46.271 ps.
Supply energy falls from [82.979 pJ](../routed_pvt/folded_dot_ff.json)
to 59.216 pJ per launch, a 28.6% reduction.

Both fast-corner runs ramp the supply for 900 ps and start the pulse
audit and energy integral after 1,500 ps. Two data drivers cross half
supply during startup under clear. No receiver input crosses half
supply and Q peaks at 0.282388 V with the replacement cells. The
startup check verifies that the circuit settles before clear release
at the source at 1,600 ps. Counting the startup transients as data
would fail the pulse checks.

The [slow corner](evidence/drive_ss.json) **fails** at 1.40 V and
−40 °C with 2,160 ps spacing. The replacement produces all 60 expected
receiver pulses at half supply, up from
[51 with the original](../routed_pvt/folded_dot_ss.json). Two outputs
fall short of the 1.26 V requirement. On the fifth word, `n304`
reaches 1.20551 V and `t305` reaches 1.03817 V. The latter drives the
receiver for bit 8. There are five, five and four incorrect or
unsettled bits at 6,050, 6,070 and 6,090 ps. No read time works across
all six words.

## Reproduce

Run from `wave-physical` with Python 3.10 or later. The checks re-integrate
the compressed signed current samples, match extracted devices to the
schematic and check the fixed readings against the arithmetic reference.

```sh
python3 -BS -m unittest surfing.boost_power.test_boost_power
python3 -BS surfing/boost_power/check.py
```

To regenerate layouts, use the [Magic and KLayout setup](../layout/README.md#rebuild-and-check).
Each command writes into a new directory.

```sh
root=$(mktemp -d /dev/shm/boost.XXXXXX)
nice -n 15 python3 -BS surfing/boost_power/layout.py "$root/weak"
nice -n 15 python3 -BS surfing/boost_power/layout.py "$root/drive" --drive
for family in weak drive; do
  for ext in json lef spice; do
    cmp "$root/$family/$family.$ext" "surfing/boost_power/$family.$ext"
  done
done
```

Prepare the [folded route](../folded_rc/README.md#reproduce-the-tests)
and [ngspice models](../README.md#reproduce) first. The simulator
writes `summary.json`, `supply.iv.gz`, the SPICE deck, log, raw trace and
full report under `$root/<mode>_<test>/`. Each invocation returns 1 if
any requested test fails. Use `--measure-only` to recheck an existing
simulation. The first three commands include the rejected trials above.

```sh
python3 -BS surfing/boost_power/run.py "$root" --mode no_boost carry
python3 -BS surfing/boost_power/run.py "$root" --mode parity_only carry
python3 -BS surfing/boost_power/run.py "$root" --mode weak carry challenge
python3 -BS surfing/boost_power/run.py "$root" --mode drive challenge carry standard early late holdout
python3 -BS surfing/boost_power/waveforms.py "$root"
python3 -BS surfing/boost_power/probe.py "$root"
python3 -BS surfing/boost_power/probe.py "$root" --scaled
python3 -BS surfing/boost_power/run.py "$root" --mode drive ff ss
python3 -BS surfing/boost_power/run.py "$root" --mode folded holdout
```

To recheck measured runs against the original decks, archive them
under a new directory. The [archiver](archive.py) verifies the raw
sample and library hashes, undoes the master substitutions and checks
the original deck hash before saving the current trace and summary.

```sh
python3 -BS surfing/boost_power/archive.py "$root/replay" "$root"/drive_* "$root"/weak_* \
  "$root/no_boost_carry" "$root/parity_only_carry" "$root/folded_holdout"
python3 -BS surfing/boost_power/check.py "$root/replay"
```

For an unmodified control use `--mode folded` with the same test name.
The signal network has 2,159 resistors, 2,803 grounded capacitors and
7,775 coupling capacitors. The [runner](run.py) keeps the original
route annotation. The library in the run directory is named
`folded.spice` even in a substitution. Its hash identifies the actual
cell models. Supply energy integrates signed `−VDD × I(Vdd)` over the
measured interval, including drain, divided by the number of input
words. The ideal sources drive 30 ps ramps. Each output sees 6 fF.
