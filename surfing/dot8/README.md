# Issue two useful waves through one registered DOT4

A single [SKY130 DOT4 route](../registered_route/README.md) returned
**both 10-bit sums at the next 6,200 ps CPU edge** for two consecutive
[DOT8 requests](../../../wave-rv32/surfing/dot8/CORE.md). The [connected
transient](cpu.json) includes the clock generator, operand flops, mux,
transmitters, arithmetic, receivers and result storage. All five local
pulses per request come from HD transistors. The test uses TT devices,
1.8 V, 25 °C and a 5 ps maximum timestep.

| Issue (ps) | A | B | Read (ps) | Saved lower sum | Macro upper sum | Expected WB sum |
| ---: | --- | --- | ---: | ---: | ---: | ---: |
| 800 | `fedcba91` | `12345678` | 7,000 | 186 | 130 | 316 |
| 7,000 | `ffffffff` | `ffffffff` | 13,200 | 900 | 900 | 1,800 |

Each four-bit lane is unsigned. The [CPU](../../../wave-rv32/timing/dot8/README.md)
supplies the control, 20 return flops and 11-bit addition into writeback.
This simulation stops at the return pins and checks both halves separately.
The issue schedule corresponds to 161.29 million DOT8 requests/s. The
conventional parallel implementation also meets the processor clock.

## Follow the first request

![Measured clock, transmitter, arithmetic, receiver and storage voltages for the first request](waveform.svg)

Blue shows clocks and control. Teal highlights the lower half and
orange highlights the upper half. The macro Q3 trace carries both
values in sequence. Each line shows one node voltage. A pulse on a
zero rail communicates a zero. A low voltage on both rails marks
the gap between pulses.

1. At issue, 64 `dfxtp_1` flops sample A and B. A bank of NAND muxes and
   `clkbuf_4` drivers supplies `{B[15:0], A[15:0]}` and then
   `{B[31:16], A[31:16]}`. The [burst generator](../burst_clock/README.md)
   raises the local clock at +1,199.477 and +1,839.456 ps. Select rises at
   +1,449.130 ps and holds the upper half through three more clocks.
2. The second wave's 64 transmitter outputs cross half supply at
   +2,611.450 to +2,686.547 ps. Throughout that interval, 52 arithmetic
   gates from the first wave remain high. All 64 new partial products
   rise before the first old receiver pulse, with 29.262 ps to spare.
3. **The shaded interval spans +2,922.5 to +2,987.5 ps.** All 64
   level-1 pairs of the new wave and all 14 level-6 pairs of the old
   wave simultaneously meet the 10/90% limits. At +2,947.5 ps, the
   vectors are `0x1111222033034400` and `0x1069` respectively, with
   the lowest gate ID in the least significant bit. The two inputs
   differ at 14 product gates and four level-6 gates.
4. The fourth local clock captures the lower sum. On the fifth,
   the macro captures the upper sum while ten extra flops save the
   previous macro Q. For bit 3, the fifth macro edge arrives at
   +4,198.506 ps and the save edge at +4,239.843 ps. Macro Q3 changes
   from one to zero at +4,401.384 ps. Saved Q3 reaches one at
   +4,482.649 ps. Both values remain available at +6,200 ps.

The [plot data](waveform.json) store absolute ps and mV.
`signals` maps each node to time/voltage pairs. The [exporter](waveform.py)
keeps enough points for a maximum 5 mV interpolation error at the rounded
samples. `overlap.pins` records each gate's one and zero rail voltages,
50% pulse rise and fall, then the start and end of its joint 10/90%
interval. The checks use the original samples before plot reduction.

## Timing at the pins

Across both commands, local periods span 639.900–639.986 ps. High time
is 329.012–329.157 ps at the generator and 301.324–301.993 ps at the
[driven port](../root_drive/README.md). The last three pulses of each
burst repeat the upper operand to drain the interface. The
[drain gating experiment](../burst_energy/README.md) suppresses that
extra arithmetic activity while retaining the five interface clocks.

The [checker](measure.py) counts 3,060 ordered dual-rail driver pulses,
5,340 logic input pulses, 100 receiver input pulses and 2,740 timing
leaf pulses. The lowest active peak is 1.68267 V. The worst joint
reset trough between pulses is 0.02372 V. The last 877.5 ps are quiet
on all 2,034 monitored pulse nodes.

| Bank or pin | Measured setup / hold (ps) | Required (ps) | Margin (ps) |
| --- | ---: | ---: | ---: |
| Operand DFFs | 357.5 / 780 | 170 / 38 | 187.5 / 742 |
| Request latch | 272.5 / 780 | 197 / 32 | 75.5 / 748 |
| Routed input latches | 202.893 / 375.893 | 190 / 26 | 12.893 / 349.893 |
| TX data lead / trail | 28.741 / 65.950 | 20 / 26 | **8.741** / 39.950 |
| Routed output DFFs | 305.336 / 89.440 | 172 / 38 | 133.336 / 51.440 |
| Save DFFs | 305.148 / 127.657 | 190 / 38 | 115.148 / 89.657 |
| CPU return pins | 1,512.5 / 780 | 190 / 38 | 1,322.5 / 742 |

Data must stay inside its 10/90% band around each local clock crossing
at half supply. At the transmitter, the band must cover the full 10%
enable pulse plus the two guards. The [TT Liberty bounds](../readout/liberty.py)
use measured 20–80% slew and the [registered timing guards](../readout/REGISTERED.md).
The request latch adds 32 ps on setup and hold. CPU high and low widths
use 29 ps of extra margin.

The macro flops for bits 0–6 sample 432.338–439.571 ps after a generator
rise. Bits 7–9 sample 611.418–614.277 ps after it. Three and seven
inverters on the falling edge supply the corresponding save clocks,
480.514–480.663 and 633.373–633.540 ps after that same rise. The
first three macro edges fill the pipeline. The first save edge sees
uninitialized Q and has no data contract.

All 20 returned bits are stable together from 5,487.5 to 8,857.5 ps
and from 11,687.5 ps through the end at 13,980 ps. The last 780 ps
of hold reflect that stop time. Across the guarded CPU apertures, the
largest low is 0.0025 mV and the smallest high is 1,799.9943 mV.
Maximum output slew is 104.226 ps. In `pins[].bits`, each row gives
the fourth macro edge, fifth save edge, fifth macro edge, then three
triples of bit value and 10/90% interval endpoints. The triples
describe the old Q at the save edge and both Qs at the CPU sample.

**Mux return glitch.** When select falls after drain, every latch D
input that should stay high briefly dips below 1.62 V. This affects
11 pins on the first request and 32 on the second. The lowest is 1.197282 V
on `pin_xl31_d`. The corresponding TX data pins stay above 1.789 V.
The latch slew check covers transitions from issue through select
release. Setup and hold use the entire waveform. The separate idle
check rejects a half-supply crossing or loss of a valid high at TX.
The idle behavior depends on the loads and requires rechecking after
routing.

## Move the mux switch earlier

The [launch probe](trim.json) flips all 32 channels from packed
`ffff0000` to `0000ffff`. It retains 158 routed instances and grounds
coupling to omitted nets. The macro outputs driving the save flops
are fixed at zero. Reducing the effective load on `burst_set_n` by
5 fF moved select 12.105 ps earlier. Advancing select improves lead
on the second pulse and costs trail on the first.

| Load (fF) | Probe lead / trail margin (ps) | Connected lead / trail margin (ps) |
| ---: | ---: | ---: |
| 14.41 | 12.931 / 38.462 | [8.741 / 39.950](cpu.json) |
| 9.41 | 26.134 / 28.264 | [19.502 / 24.773](cpu_trim.json) |

The connected 9.41 fF run keeps the same two return intervals and
raises the smallest guarded margin to 19.502 ps on TX18. It draws
739.945 pJ over the same 13.98 ns. The idle mux dip persists at
1.19726 V. The measured change quantifies sensitivity to this single
load. It gives no bound on variation across the circuit.

## Physical scope and cost

The [bench](bench.py) keeps all 2,576 device endpoints, 2,419 resistors,
3,185 grounded capacitors and 6,656 coupling capacitors in the registered
route. The generator, driver and wrapper use transistor models and
lumped local loads. Their interconnect has no layout extraction. Each
return pin drives 6 fF. Macro Q also drives the save flop's D input.

| Circuit | Instances | Occupied cell area (µm²) |
| --- | ---: | ---: |
| Routed DOT4 with launch and capture | 546 | 15,217.0944 |
| Root clock driver pair | 2 | 35.0336 |
| Burst generator | 50 | 336.5728 |
| Operand bank, mux, buffers and save bank | 218 | 2,215.8752 |
| Total | 816 | 17,804.5760 |

The CPU area estimate already includes the 64 operand flops. Subtract
their 1,281.2288 µm² once when combining the two totals. The estimate
excludes whitespace, distribution and the physical cost of realizing
the assumed local shunts.

The default run draws **739.984 pJ** over 13.98 ns, or 369.992 pJ per
accepted request including fill, drain and final zero reload. The two
6,200 ps intervals draw 366.368 and 362.855 pJ. Peak sampled supply
current reaches 74.696 mA. The integral uses the trapezoidal rule on
`−1.8 × I(Vdd)` with a common ideal supply. It excludes work by the
ideal CPU clock, reset, request and operand sources.

The CPU edges have 380 ps high time and 100 ps linear ramps. Operand
and request changes center 400 ps before the edge with 100 ps and 80 ps
ramps respectively. Reset falls 600 ps before the first edge and stays
low. The [clock fixture](../burst_clock/README.md#check-the-loaded-clock)
misses enable setup by 6 ps if request and reset change together
350 ps before issue. These stimuli exercise only one point in the
controller's slew and timing ranges. The [mapped operand inputs](../../../wave-rv32/timing/dot8/README.md#connect-one-shared-dot4)
reach 398 ps slew. Bounding the TT table through 400 ps raises the
guarded input setup requirement to 319 ps. Neither transient exercises
those slow edges, reset during a burst, process variation, clock-tree
skew or supply droop.

## Reproduce

With Python 3.10+ and the sibling checkouts, run from `wave-physical`.
The offline checks replay the two partial reads, simultaneous arithmetic
vectors, pulse counts, pin margins and cost calculations. They check
the archived extrema. Recomputing them requires the raw transients.

```sh
python3 -B surfing/dot8/verify.py
python3 -B -m unittest discover -s surfing/dot8
```

For a live comparison, use the [ngspice setup](../README.md#reproduce)
and [build the registered dot](../registered_route/README.md#reproduce-the-dot).
Use a fresh work directory and run one simulation at a time.

```sh
suite=surfing/dot8
work=$(mktemp -d)
python3 -B "$suite/verify.py" --route
nice -n 15 python3 -B "$suite/bench.py" "$work/cpu" --simulate
nice -n 15 python3 -B "$suite/bench.py" "$work/cpu_trim" --simulate --select-ff 9.41
nice -n 15 python3 -B "$suite/trim.py" "$work/probe" --simulate --load 14.41
nice -n 15 python3 -B "$suite/trim.py" "$work/probe_trim" --simulate --load 9.41
python3 -B "$suite/waveform.py" "$work/cpu/trace.raw" "$work/plot"
```

`--route` compares the regenerated netlists with all four deck hashes.
The full runs use ngspice 45.2 with KLU and DC `.nodeset` guesses for
unreset storage. The guesses do not force any transient values. The
smaller probes use SPARSE without those guesses. Each simulation
writes `run.sp`, `run.log` and `trace.raw`. The full bench writes
`results.json`. The probe prints its JSON. Omit `--simulate` to
remeasure matching files. The plot exporter requires the exact
archived waveform payload.
