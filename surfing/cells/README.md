# Dual-rail arithmetic cells

The [cells](dual.spice) encode each bit with a pulse on either the
true rail or the false rail. Both rails rest low. Include
[`and.spice`](../and.spice) first to define the transistor wrappers
and inverters. Connect the positive supply to `vdd` and use node
`0` for ground.

| Subcircuit | Pins in order | True output | MOS devices |
| --- | --- | --- | ---: |
| `sbuf` | `at af fast yt yf vdd` | A | 26 |
| `sxor` | `at af bt bf fast yt yf vdd` | A XOR B | 30 |
| `sand` | `at af bt bf fast yt yf vdd` | A AND B | 30 |
| `smaj` | `at af bt bf ct cf fast yt yf vdd` | At least two of A, B and C | 34 |

Use `yf` for the complement. For example, `sxor` produces XNOR there.
The [two-bit adder](../arithmetic/README.md) uses the pair XOR and majority
as the first level of a full adder. An XOR with the third input produces
the sum in the next level.

Each rail uses a self-resetting output stage and one or more series
pairs of NMOS devices. As in
[Winters and Greenstreet, Figs. 8–9](https://www.cs.ubc.ca/~mrg/mypapers/micro03.pdf#page=8),
`fast` turns off a keeper and starts raising the output. The two gates
of a pair must conduct together long enough to discharge the dynamic
node. In `sand`, the false rail includes each of `00`, `01` and `10`
so even a zero operand waits for its partner. The majority can fire
on the second matching input. If all three agree, three branches
conduct together and the output can arrive much earlier.

## What a timing step must cover

The [timing chain](../pulses/README.md) supplies a pulse at each logic
level. To pull arrivals back toward the pulse, the slowest assisted
event must outrun the timing step and the fastest unassisted event
must lag behind. For the isolated cells, each corner has a conflict.
The time columns below are in ps.

| Process, voltage and temperature | Best common assisted delay | Fastest with `fast` low | Largest required overlap tested | Latest reset |
| --- | ---: | ---: | ---: | ---: |
| [TT](tt.json), 1.80 V, 25 °C | 71.521 | 63.257 | 72 | 395 |
| [FF](ff.json), 1.95 V, −40 °C | 44.476 | 39.354 | 48 | 253 |
| [SS](ss.json), 1.40 V, −40 °C | 240.663 | 220.825 | 212 | 1312 |

For each phase take the maximum delay across patterns, cells and loads,
then take the minimum across phases. That gives the first timing column.
The lightly loaded, unanimous majority sets the second column. Because
the first exceeds the second, a common step cannot meet both speed
inequalities across this sample. This does not rule out a particular
finite arithmetic path. The [loaded majority experiment](balanced/README.md)
tests how limiting the discharge current changes that conflict. The
[resized gates](sizing/README.md) adjust the stacks for one or two
loads. The [extracted adder](extracted/README.md) compares the original
and current-limited majority at the receiver.

## Read the measurements

Each input rail drives two 1.5 µm NMOS gates. Each `fast` pin drives
two 0.8 µm NMOS and two 0.42 µm PMOS gates. The isolated delay tables
use **6 or 11 fF per output rail** as a load estimate, allowing 1 fF
for local wire and 5 fF per receiver. Treat a 6 fF terminal as fanout
one in these tables. A connected transistor input has a voltage- and
state-dependent load. Use the [connected circuit](../arithmetic/README.md)
to check slew and pulse reshaping.

The [driver](characterize.py) applies simultaneous data edges and a
prescribed timing pulse. A row corresponds to an operation, its binary
`pattern` in A, B, C order and its `fanout`. Each measurement slot lasts
seven input widths. One pulse conditions the circuit before the
`fast`-disabled control for each pattern. All times below are in ps.

| Corner | Data width | Timing width | Linear edge duration | Max timestep |
| --- | ---: | ---: | ---: | ---: |
| TT | 180 | 244 | 80 | 3.731 |
| FF | 120 | 158 | 55 | 2.451 |
| SS | 530 | 759 | 250 | 10.871 |

* `phase_ps` is the data rise minus the timing rise. The 26 samples
  range from −70% to +155% of timing width, rounded to integer ps.
  `delay_ps` measures input rise to output rise. `width_ps` measures
  the high pulse. Crossings use half supply and linear interpolation.
* Every nominal pulse crosses half supply twice on the expected rail,
  reaches 90% of supply and leaves the other rail below half supply.
  `wrong_peak_fraction` records the highest opposite-rail voltage
  divided by supply. `recovery_ps` includes late timing pulses. It
  extends from the data rise through the last sampled excursion of
  either output above 10% or either dynamic node or reset gate below
  90%, plus one maximum timestep. Use it as a spacing screen.
* For `min_overlap_ps`, hold the later edge one sixth of a data width
  ahead of `fast`. Advance each member of the enabling pair separately
  by 10–100% of a pulse width in ten steps. Keep the smallest tested
  overlap for which that point and every wider overlap passed in
  both directions. A unanimous majority uses the largest two-of-three
  requirement. A buffer has no second input to align.
* `width_pass` uses the same phase and simultaneous inputs. Pulse
  widths from 50% to 250% of nominal passed at all seven sampled
  settings. These isolated checks do not establish a repetition rate.

## Reproduce the curves

Run from `wave-physical` with Python 3.10+. The offline checks verify
the truth tables, coverage, measurement logic and source hashes.

```sh
python3 -B -m unittest discover -s surfing/cells
```

With ngspice 45.2, the following commands use the same
[pinned SKY130 models](../models.sha256) as the
[isolated AND experiment](../README.md#reproduce-the-isolated-gate-and-six-stage-control).
The first run downloads about 6 MB. Add `--corner tt` to measure TT only.

```sh
python3 -B surfing/cells/characterize.py
for corner in tt ff ss
do
  cmp "surfing/cells/$corner.json" "build/surfing/cells/$corner.json"
done
```

Inspect `build/surfing/cells/*.log` for simulator diagnostics. Rerun a
saved deck from that directory with `ngspice -n -b tt_sxor_6ff.sp` to
retain its sampled voltages in `tt_sxor_6ff.dat`.
