# Check registered FEC kernels on SKY130

These circuits process independent inputs on consecutive rising clock
edges. The [partial syndrome](../../../wave-array/surfing/fec/syndrome/)
kernels evaluate four or eight 10-bit symbols at α¹⁷. The [Forney
products](../../../wave-array/surfing/fec/eval/products/) compute `d³`
or `d¹⁵` on one decoder lane. They share the field polynomial
`x¹⁰ + x³ + 1`. Each graph returns ten bits. The transistor measurements
cover one registered kernel. A full decoder also needs the other
syndromes, the key equation, root finding, the rest of the magnitude
calculation and the framing logic.

## Inputs and expected answers

The first column of each `train.hex` and `holdout.hex` is the input.
The second is the expected output. The two bursts share no input value.

* [Syndrome inputs](stream.json) come from the CAE `wave-fec` regression.
  The first symbol occupies bits 9 to 0. The four-symbol kernel uses the
  low 40 bits of the eight-symbol launch. Training alternates widely
  separated values, including zero and all ones. The independent check
  uses consecutive kernel records 170 through 177. The kernel is active
  on every supplied clock regardless of the enclosing stream's valid flag.
* [Forney inputs](products.json) come from the first correctable codeword
  in the [CAE product trace](../../../wave-array/surfing/fec/eval/products/trace.json).
  Lane zero finds roots on 15 consecutive clocks at symbol positions
  0, 8, …, 112. Training uses the last seven. Validation uses the first
  eight in order. Each denominator `D` is nonzero and multiplying it
  by the recorded correction `MAG` gives the evaluator value `N`.

[streams.py](streams.py) checks the syndrome parity matrix on every
basis vector. [forney.py](forney.py) compares both nonlinear graphs
against polynomial multiplication on all 1,024 input values. The
registered bench sends one input per clock, then repeats the final
operand during drain. The held-out simulation starts only after
the [scheduler](../compile_io/schedule.py) freezes a passing training
setting.

## Interpret the measurements

The [summary](summary.json) records each training attempt and any
subsequent validation. A qualified trial passes the electrical checks
and keeps a launch reserve of at least two simulation steps. Only
a separate successful burst at the frozen setting sets `verified`.
All times below are in ps. The nominal tests use the compiler's
estimated wires. A coupled test uses the routed signal network with
the extracted resistors and both ground and mutual capacitors.

TT uses a 1.80 V supply at 25 °C. The clock and input sources have
80 ps linear ramps. Clock buffers, input latches, pulse transmitters,
timing chains, logic, receivers and the output flop bank draw current
from the measured supply. The ideal off-block sources contribute no
energy to this measurement. Every output drives 6 fF. The first root
rises at 200 ps. Input phase is the displacement of the input ramp
center from the rising root. The first input is present at startup.

A result launched at edge `n` must settle at every output flop before
its own delayed clock at `n + k`. The fixed read samples the registered
word at the selected delay from edge `n` and 20 ps to either side.
The check includes both polarities, all active and drain pulses,
return to spacer, launch stability, setup, hold and clock pulse widths.
The supply integral splits at each rising edge. For `N` useful inputs,

* `energy_pj_per_useful` includes startup, drain and the quiet tail,
  divided by `N`.
* `occupied_pj` averages intervals starting at edges `k` through
  `N − 1`. Each contains both a useful launch and a useful capture.
* `common_pj` starts at the later of `k` and edge 3 for the shared
  comparison with the conventional circuit. The deeper fifteenth-power
  comparison uses edge 4 instead of edge 3.

### Distinguish register latency from waves in logic

[activity.py](activity.py) checks each source rail against the graph
value for that launch. Every entry in `activity.json` gives the bit,
the rising and falling half-supply crossings, and the first and last
samples in the longest full-swing interval. During that interval the
active rail stays at or above 90% of supply while its complement stays
at or below 10%. Each adjacent pair of useful inputs gets three checks.

* `full_word_pairs` counts the times the last transmitter of the new
  word crossed half supply before the first old receiver input rose.
* `coincident_internal_pairs` counts old and new arithmetic pulses
  present together for more than two maximum timesteps. This excludes
  transmitters, relays and gates directly driving the receiver bank.
* `coincident_level_pairs` requires a common interval on every gate
  of each participating level, including relays. Each such level
  contains an internal arithmetic gate.

The [four-symbol estimated trial](measurements/estimated4/schedule.json)
at period 720 and high time 360 first failed transmitter setup by
10.766 ps. Automatic phase balancing moved every input from −144
to −235. The retest passed at `k = 2` with a fixed read at 2,253.
Its smallest transmitter, setup and hold margins were 37.208, 231.330
and 56.209 ps. The occupied intervals averaged 31.571 pJ.

The old word had already reached a receiver 405–413 ps before the last
transmitter of the next word rose. None of the seven adjacent launches
overlapped inside the arithmetic gates. The receiver holds a decoded
value while waiting for the capture clock. Two-cycle register latency
alone therefore gives no evidence of multiple waves in this logic.

For each passing trial, `two_steps_clear` asks whether the launch,
setup, hold and clock width margins, the shortest half-supply pulse
and the shortest sampled full-swing source interval all span at
least two maximum timesteps. This flags sensitivity to sampling
without changing the electrical verdict. The [PVT timing
budgets](../registered_pvt/limits.py) already include guards. The
difference between a measured slew and its rounded table ceiling
is excluded from this margin.

## Reproduce the checks

From `wave-physical`, replay the archived events without running
a simulator.

```sh
python3 -B -m unittest discover -s surfing/fec -v
python3 -B -m surfing.fec.report
```

To bind the inputs to fresh RTL captures, start from the same
directory with sibling checkouts. Substitute the two run directories
printed by the [CAE launcher](../../../wave-lab/README.md).

```sh
(
  cd ../wave-array
  ../wave-lab/scripts/cae.sh wave-fec
  ../wave-lab/scripts/cae.sh wave-fec-products
  python3 -B surfing/fec/eval/products/trace.py --run build/vcs/run.PRODUCTS
)
python3 -B -m surfing.fec.streams --cae ../wave-array/build/vcs/run.SYNDROME
python3 -B -m surfing.fec.forney --trace ../wave-array/surfing/fec/eval/products/trace.json
```

### Rebuild registered tests

Use the [physical setup](../../README.md) for `SKY130HD`, the
transistor models and ngspice with KLU. The following commands start
in `wave-physical`. Generate RTL with the two source generators and
unpack the [audited mixed routes](../compile_io/ROUTING.md).

```sh
(
  cd ../wave-array
  python3 -B surfing/fec/syndrome/generate.py
  python3 -B surfing/fec/eval/products/generate.py
)
work=$(mktemp -d)
for top in fec4_wave fec_pow3_wave; do
  tar xJf "surfing/compile_io/evidence/routes/$top.tar.xz" -C "$work"
done
```

For the initial estimated tests, the [compiler driver](../../../wave-lab/examples/surf_block/)
stops after training. The four-symbol graph uses the linear mapper
and duplicate launches. The cube uses the generic mapper. Both use
the Weak library, relay scheduling and the same registration policy.

```sh
(
  cd ../wave-lab
  f=../wave-physical/surfing/fec
  rtl=../wave-array/build/fec
  nice -n 16 python3 -B scripts/surf_block.py --auto --mapper linear \
    --score cells --weak --scheduler relay --registered --balance --spread \
    --allow-bypass --duplicate --top fec4_wave --rtl "$rtl/syndrome/fec4.sv" \
    --train "$f/fec4_wave/train.hex" --stop-after train --out "$work/estimated4"
  nice -n 16 python3 -B scripts/surf_block.py --auto --mapper generic \
    --score cells --weak --scheduler relay --registered --balance --spread \
    --top fec_pow3_wave --rtl "$rtl/products/fec_pow3.sv" \
    --train "$f/fec_pow3_wave/train.hex" --stop-after train --out "$work/estimatedPow3"
)
```

To include coupled wiring and the independent verification burst, keep
the same graph options and pass the extracted directory to `--route`.
The driver rebuilds the hardware description before attaching the
SPEF. For example, use this command for the four-symbol kernel.

```sh
(
  cd ../wave-lab
  f=../wave-physical/surfing/fec/fec4_wave
  nice -n 16 python3 -B scripts/surf_block.py --auto --mapper linear \
    --score cells --weak --scheduler relay --registered --balance --spread \
    --allow-bypass --duplicate --top fec4_wave \
    --rtl ../wave-array/build/fec/syndrome/fec4.sv \
    --train "$f/train.hex" --holdout "$f/holdout.hex" \
    --route "$work/fec4_wave" --out "$work/coupled4"
)
```

Add `--stop-after route` to verify a layout without a transient. Use
a fresh output directory for each command. For a measured run with
an archived name, `--compare` checks that the automatic settings,
deck, sample payload, activity and reports reproduce. The sampled
payload can differ across simulator builds.

```sh
python3 -B -m surfing.fec.report --compare "$work/estimated4"
```
