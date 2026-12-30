# Trade launch rate for lower dot-product energy

Lowering the supply from 1.8 to 1.4 V cut energy per result by
**41.1%** on six independent inputs to the same pre-route dot product.
Both TT simulations at 25 °C accepted one word every 1,200 ps, or
833 million dots/s during the burst. The 1.4 V read moved 1,005 ps
later. Each circuit passed 1,836 driver pulse checks and 60 stored-bit
checks. The timing network is part of the total.

| Supply | Read (ps) | Common Q interval (ps) | Burst pJ/dot | Timing pJ/dot | Occupied pJ/cycle | Occupied mW |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [1.8 V](evidence/control/results.json) | 2,027 | 1,667.5–2,422.5 | 44.931 | 11.466 | 45.018 | 37.51 |
| [1.4 V](evidence/low/results.json) | 3,032 | 2,927.5–3,282.5 | 26.480 | 6.773 | 26.519 | 22.10 |

At 1.4 V at least 63 arithmetic gates still carried the preceding word
from the first to the last transmitter rise of each new word. In the
closest case the first previous result reached a receiver 9.508 ps
before the last new transmitter rose. The overlap therefore covers
part of the datapath. The shortest observed joint reset was 220 ps
at `t182`/`n182`.

The [1.4 V run at the original 720 ps period](evidence/fast/results.json)
failed on three pilot inputs. All 822 expected timing leaf rises crossed
half supply, but `f112` reached only 0.922 V on its second pulse against
a 1.26 V requirement. The checker rejected 160 timing pins, 32 held
inputs, 67 driver pairs and five receiver pairs. The two rails at
gate 129 never reset together between its first two pulses. There was
no common Q interval. These two tested periods do not locate the
fastest working clock.

## Freeze the clock and read phases

Use the [compiled TX2 dot](../compile_energy/README.md#combine-launch-sharing-and-library-selection)
with 32 dual-output transmitters, 242 Weak gates and ten latch outputs.
The [generated timing circuit](../compile/README.md#hardware-and-timing-assumptions)
uses 32 spine inverters, 12 pulse shapers, 16 branch inverters and 43 leaf
inverters. The extracted cell models drive the compiler's estimated wires
and 6 fF per Q output. One ideal supply powers all cells. The ideal clock,
held data and reset sources use its amplitude and 30 ps ramps.

The [1.4 V pilot](evidence/pilot/results.json) uses the first three
training inputs from the [1.8 V run](../compile_energy/evidence/weak_dot_train.json).
Stretch the 720 ps root period to 1,200 ps, keep 50% duty and move the
data transitions from 70 to 115 ps after the rising edge. Both holdouts
use this same schedule. The low-voltage read is the midpoint of the
pilot's widest common Q interval, rounded to 3,032 ps. For the 1.8 V
control add half the 480 ps period increase to the earlier 1,787 ps
read, giving 2,027 ps. These delays observe the latches without adding
a read clock or load.

The [input generator](trial.py) uses seed 140025. Its twelve distinct
16-bit operands exclude those of the earlier compiled bursts, the
[development cases](../rc_crosscheck/challenge.py) and the
[drive holdout](../boost_power/holdout.py). Both voltage settings
use all six words. Their sums are 416, 511, 512, 46, 512 and 511.
The [electrical checks](../compile/check.py) cover the held inputs,
timing pulses, polarity, 90% peak, joint reset below 10%, gate input
overlap, spacing and the ten Q bits at each read and 20 ps on either
side. A correct sum cannot override an internal failure.

## Model limits

The [SKY130 transistor models](../README.md#reproduce-the-isolated-gate-and-six-stage-control)
use the same TT parameters at both supplies. SkyWater lists drain and
gate voltages relative to source of 0 to 1.95 V for the
[1.8 V NMOS](https://skywater-pdk.readthedocs.io/en/main/rules/device-details.html#v-nmos-fet)
and 0 to −1.95 V for the
[1.8 V PMOS](https://skywater-pdk.readthedocs.io/en/main/rules/device-details.html#v-pmos-fet).
Arithmetic outputs ranged from −0.129 to 1.947 V in the control and
−0.149 to 1.550 V at reduced supply. The traces show overshoot and
undershoot and omit some internal transistor terminals. They cannot
establish that every device bias stays in range. The 1.4 V point is
an exploratory TT simulation without characterized low-voltage timing
or a variation guarantee.

## Account for the supply current

Series probes split the current into eleven cell families without
changing their supply voltage. The sum must match the signed VDD
current within 10 nA at every saved sample. The [integrator](current.py)
uses the trapezoidal rule for `−VDD × I(Vdd)`, including initialization
and settling for five periods after the final rising edge. No extra
clocks run while the circuit settles. The integral excludes the ideal
clock, data and reset sources. Each `current.iv.gz` stores little-endian
double triples of time in ps, signed current into the supply source
in A and signed current delivered to the timing network in A.

The two holdouts have the same 12.2 ns simulation span. Occupied
energy averages the three full root periods beginning at edges 3, 4
and 5, counting the first rising edge as 0. These are the intervals
after both circuits have produced their first result and while both
still launch a new word.

## How much room remains for a registered tile?

The [registered `pipe2d` measurement](../matched_power/README.md) used
four dots per tile at 1.8 V, 2,385 ps between launches and a different
six-word stream with one repeat. Compare its 2× and 4× energy budgets
with **four independent copies** of the measured 1.4 V dot.
All entries are pJ per tile. The last column subtracts those four copies
from the 4× budget.

| Window | 2× budget | 4× budget | Four copies | Room at 4× |
| --- | ---: | ---: | ---: | ---: |
| Full burst per result | 54.65 | 109.31 | 105.92 | +3.39 |
| Occupied cycles 3–5 | 47.90 | 95.79 | 106.07 | −10.28 |
| Changed inputs on cycles 3–4 | 59.58 | 119.16 | 106.56 | +12.60 |

The 2× burst budget leaves 13.66 pJ per dot. At 1.4 V, the 54 majority
gates use 5.59 pJ per dot and the 54 three-input XORs use 5.05 pJ.
Those gates and the timing network alone use 17.42 pJ. Cutting only
relays and transmitters cannot reach 2× at the measured costs.

Changing the traffic window changes the sign of the remaining budget.
The dot excludes registered launch and capture, their clocks, the root
driver and any level conversion. A connected tile could share inputs
but would also change the routing, clock loads and drain activity.
The fixed clock period here only matches the two voltages on one dot.
To compare tiles, measure the [registered circuit](../power_tile/README.md)
and its pipeline at the same rate on the same inputs, letting both
choose a supply that passes their timing and pulse checks.

At 1.4 V the observed Q interval starts 72.5 ps before the falling edge
at 2½ periods. A receiver would need to fit setup, clock skew and
variation into that interval. Additional loading and the flop's
low-voltage timing still need measurement.

## Reproduce the runs

From `wave-physical`, verify the saved currents, operands, read selection
and pulse summaries. With Yosys on `PATH` the test also regenerates the
mapped graph and checks the SPICE deck hashes.

```sh
python3 -BS -m unittest surfing.voltage_energy.test_voltage
python3 -BS -m surfing.voltage_energy.compare
```

For new transients use the [compiler prerequisites](../compile/README.md#run-the-adder)
and a fresh scratch directory. Run one simulation at a time.

```sh
work=$(mktemp -d /dev/shm/voltage.XXXXXXXX)
(
  cd ../wave-eda
  python3 -B -m surfing.lower frontend/dot4.json ../wave-array/rtl/dot4.sv \
    --mapper auto --scheduler auto --score energy --duplicate --capture-lead 2 \
    --out "$work"
)
for case_name in pilot low control; do
  nice -n 15 python3 -BS -m surfing.voltage_energy "$work/dot4_wave.json" "$work" "$case_name" || break
done
python3 -BS -m surfing.voltage_energy.compare "$work"
nice -n 15 python3 -BS -m surfing.voltage_energy "$work/dot4_wave.json" "$work" fast
```

The last command reproduces the 720 ps failure and exits 1.
Each case writes `results.json`, `current.iv.gz`, the deck, log and raw
samples to `$work/<case>/`. Add `--measure-only` to reuse `parts.raw` in
that directory. The archived reports use ngspice 45.2 with a 5 ps
maximum step.
