# Match a dual-rail gate to one or two loads

The [sized cells](sized.spice) use the pin order of the
[original cells](../dual.spice). Include [the transistor wrappers](../../and.spice)
first. Set `fo=2` on a gate that drives two dual-rail inputs. The default
`fo=1` covers one input or a terminal receiver. For example, an XOR driving
a sum and a carry path uses the following instance.

```spice
Xsum at af bt bf fast yt yf vdd sxor fo=2
```

Each data rail still controls 3 µm of total NMOS width. Narrower bottom
devices in the evaluation stacks slow lightly loaded outputs. In `sand`,
the true rail has only one discharge path, so the lower device in that
path gives up some width to a device on the false rail. Each fast pin
still drives two 0.42 µm PMOS and two 0.8 µm NMOS gates. Equal total
width does not guarantee equal switching capacitance.

As in the [shared-footer majority](../balanced/majority.spice), each
`smaj` rail has one extra NMOS between all three stacks and ground.
That limits the discharge current when all three inputs agree. The
footer is 0.90 µm at fanout one and 1.15 µm at fanout two. Both output
inverters use 0.6 µm NMOS and 1.7 µm PMOS. Relative to the original,
only `smaj` changes the device count. The [standard tile](../../../../wave-array/surfing/README.md)
has 216 majority cells, for 432 additional transistors. This count
does not estimate placed area.

## Check the connected timing path

The [chain test](track.py) drives two transmitters from one
[traveling clock](../../pulses/README.md). Its first two inverter pairs
use 0.8 µm NMOS, the remaining pairs 0.875 µm. Each tap feeds a
[64-slot tree](../../tree/tree.py) with spare slots represented by
capacitors. Each transmitter drives two real buffers. One branch
terminates at 6 fF, the other continues through 16 total buffer stages
to a [storage receiver](../../io/io.spice). The transmitter and internal
rails have 1 fF wire loads. Each receiver input has 3 fF and its static
output has 6 fF.

Adding 10 fF to each transmitter output rail on the second lane delays
its data. At each stage, measure the data rise relative to that gate's
own timing pulse, then compare the two lanes. The table gives the
largest absolute difference across four consecutive launches.
Both receivers held `0, 1, 1, 0` at the corresponding launch times
plus two periods. This tests the buffer path with schematic SKY130
models. It excludes the arithmetic trees and extracted layout.

| Corner | Launch period (ps) | At transmitter (ps) | After 10 buffers (ps) | After 16 buffers (ps) |
| --- | ---: | ---: | ---: | ---: |
| TT, 1.80 V, 25 °C | 1000 | 17.325 | 2.239 | 0.327 |
| FF, 1.95 V, −40 °C | 700 | 11.741 | 0.886 | 0.105 |
| SS, 1.40 V, −40 °C | 3000 | 53.486 | 19.409 | 5.511 |

## Check each gate

The [cell test](match.py) tries every input pattern at both fanouts.
One or two buffers load the output, each with 6 fF at its terminal.
Every other data rail has 1 fF of wire load. Input pulses use the
[corner widths and ramps](../characterize.py) directly (`ideal`) or
pass through a separate buffer per input (`live`). Each case uses
a slot six input widths long. After an initial all-zero launch,
each pattern runs first with the tested gate's `fast` held low and
then with assistance. The drivers and sinks have assist pulses
in both runs.

Let `F` be 85, 55 or 250 ps at TT, FF or SS. For direct drives, the
input rise is the reference. For live drives, the reference is one
`F` after the launch, and driver assist starts a quarter `F` after
launch. The tested gate's assist starts a quarter timing-pulse width
before the reference and sink assist starts one `F` after it.
The [measurements](cells.csv) use half-supply crossings from the last
enabling input to the active output. The majority uses the second
agreeing input.

One candidate step must exceed the largest assisted delay and stay
below the smallest unassisted delay. These are two sampled points per
case. A phase sweep and skewed inputs can expose failures between them.
A weak pulse invalidates that case even if the delay bounds overlap.

| Gate family and drive | TT (ps) | FF (ps) | SS (ps) |
| --- | ---: | ---: | ---: |
| Original, direct | 63.510 > 56.676 | 39.256 > 34.540 | 214.491 > 198.292 |
| Original, buffer | 61.276 > 54.278 | 36.855 > 32.870 | 215.686 > 192.332 |
| Sized, direct | 69.590–89.568 | 44.287–57.112 | 246.374–271.410 |
| Sized, buffer | 69.527–87.850, weak pulse | 42.412–53.753 | 243.438–274.415 |

A [seven-tap timing probe](track.py) with one explicit 3 fF load per
64-slot tree gives 83.045, 52.395 and 254.041 ps between its last
two pulses at TT, FF and SS. Each falls inside both sized delay
intervals at its corner. The earlier steps differ. For example, at
FF the step from tap 1 to tap 2 is 55.538 ps, above the 53.753 ps
unassisted minimum. Check which operations actually use each step.

All 216 assisted trials of the sized cells passed. Of 216 unassisted
controls, one failed. With buffer drivers at TT, `smaj` driving two
loads on input `011` emitted a 150.006 ps pulse on `yt`. It reached
1.61206 V, below the 1.620 V requirement. Both sinks still fired.
Halving the maximum timestep from 3.731 to 1.8655 ps reproduced the
failure at 1.61269 V.

The [pull-up test](majority.py) increases only the two-load majority's
output PMOS widths from 1.7 to 1.8 µm. It writes the alternate library
to `build/surfing/sizing/repair/sized.spice`. All 96 trials of that
cell passed the pulse checks. Its smallest unassisted FF delay with
buffer inputs fell to 53.010 ps, just 0.615 ps above the last probe
step. The alternate library has no connected arithmetic or layout
results here. The `majority` section of [the report](results.json)
lists delays in binary input order, `000` through `111`.

The pulse check requires one rising and one falling crossing on the
correct rail, a peak of at least 90% of supply and no half-supply
crossing on the other rail. `runt_v` records any rejected peaks in volts.
`quiet_peak` is the tested gate's inactive maximum divided by supply.
`reset_ps` ends at the first sample after the final departure of all
observed outputs from the low band or of either dynamic node or reset
gate from the high band. The bands are below 10% and above 90%.

## Test an inactive input

The [noise test](noise.py) drives `smaj` with `000`, then adds a pulse
in series with its inactive true rail at the receiving buffer. The
injected pulse begins with the receiver assist, uses the input width
and edge duration for that corner and steps from 0 to 100% of supply
in 10% increments. A false event occurs if the buffer's true output
reaches half supply. This checks one pulse shape and phase.

Both families first produce a false event at 50% injected amplitude
at TT and FF and 70% at SS. The grid cannot resolve smaller differences.
Across the cell measurements, the largest inactive output rises from
12.12% of supply in the original family to 19.52% after sizing.

## Reproduce

From `wave-physical`, check the [saved results](results.json) with Python 3.10+.

```sh
python3 -B -m unittest discover -s surfing/cells/sizing
```

To regenerate the decks and measurements, install ngspice and use the
[pinned SKY130 models](../../README.md#reproduce). The scripts keep
decks and logs under `build/surfing/sizing/<corner>/` and remove raw
vectors after reading them. The report requires all four cell runs.

```sh
p=surfing/cells/sizing
python3 -B "$p/match.py" --base
python3 -B "$p/match.py" --base --live
python3 -B "$p/match.py"
python3 -B "$p/match.py" --live
python3 -B "$p/track.py"
python3 -B "$p/majority.py"
python3 -B "$p/noise.py"
python3 -B "$p/collect.py"
cmp "$p/cells.csv" build/surfing/sizing/cells.csv
cmp "$p/results.json" build/surfing/sizing/results.json
```
