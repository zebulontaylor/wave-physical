# Limit early carries in a loaded majority gate

When all three inputs agree, three NMOS stacks discharge the same rail.
The original majority gate then fires so early that even the fastest
sampled assisted delay for a different input can be longer. Placing
[one NMOS between each rail's three branches and ground](majority.spice)
limits their combined discharge current. Its gate stays at the supply
voltage. This adds two transistors per dual-rail majority cell and
leaves the `fast` pin unchanged.

## Compare one and two receivers

The [test](compare.py) drives each output rail into 1 fF and one or two
working `sbuf` cells, with 6 fF on each buffer output. For each corner,
the table shows the largest assisted delay and the smallest disabled
delay across eight input words and both fanouts. Values are in ps. A
timing step strictly between these two values passes the sampled speed
test. The first two rows fail in every corner.

| Majority and load | TT | FF | SS |
| --- | ---: | ---: | ---: |
| [Original schematic](base.json) | 64.24 > 56.73 | 39.44 > 34.60 | 213.32 > 198.28 |
| [Original extracted cells](extracted.json) | 77.61 > 67.84 | 48.39 > 42.46 | 252.72 > 232.71 |
| [1.10 µm footer on each rail](narrow.json) | 74.79–84.54 | 45.29–52.48 | 255.29–267.60 |
| [Extracted 1.10 µm footer and buffers](extracted_footer.json) | 94.29–104.64 | 56.63–66.19 | 308.06–317.44 |
| [0.95 / 1.50 µm footer](matched.json) | 72.02–84.37 | 43.63–51.75 | 246.10–271.30 |
| [0.90 / 1.15 µm footer and resized output inverter](resized.json) | 70.46–92.04 | 42.48–57.44 | 245.88–288.06 |

Paired widths give the footer for one and two loads, respectively.
The [resized majority](../sizing/sized.spice) changes the output
inverter widths from 1.0/2.0 µm to 0.6/1.7 µm for NMOS/PMOS.
The inactive output peaks at 19.9% of supply in these trials, up
from 12.4% for the original schematic. Rows two and four use
[extracted devices and internal capacitances](../../layout/rails.spice).
Extracting the [1.10 µm version](../../layout/majority.spice) and its
buffers moves the TT interval about 20 ps later. The other rows use the
original schematic buffers as loads.

The final row includes the nominal 85, 55 and 250 ps timing steps.
At SS the assisted side has 4.124 ps of headroom. Repeating that
two-load test with a maximum timestep of 2.718 ps instead of 10.871 ps
gives 4.056 ps. Across those inputs and phases the largest change in
delay is 0.141 ps.

For an independent fractional error `e` that both lengthens the data
delay and shortens the step, the assisted side of the nominal SS test
requires `245.876 (1 + e) < 250 (1 − e)`. Checking both sides of each
interval gives approximate limits of 3.97% at TT, 2.17% at FF and
0.832% at SS. These limits apply to sampled gate delays and an assumed
step. They do not bound local variation in a connected tile.

## Stimulus and checks

Use the [cell sweep's](../README.md#read-the-measurements) process,
supply, temperature, widths and edge durations. Launch every 1000 ps
at TT, 700 ps at FF and 3000 ps at SS. For each input from `000` through
`111`, send a conditioning pulse, a pulse with assistance disabled, then
three assisted pulses. The last three put the simultaneous data edges
at −12.5%, 0% and +40% of the timing pulse width relative to its rise,
rounded to integer ps. The table compares +40% with assistance disabled.
Both the majority and buffer timing inputs use prescribed pulses, with
the buffer pulses delayed one nominal step.

Every slot must produce one full pulse on the correct rail at the
majority and a representative identical buffer. The majority's dynamic
and precharge nodes must recover within that slot. The saved cases
record phase delays in binary input order, the width range, inactive
peak and failed slots. The [extracted adder](../extracted/README.md)
tests the 1.10 µm footer with a transistor timing chain and checks
whether the pulses arrive together at the receivers.

## Reproduce

From `wave-physical`, run the [offline tests](../test_loaded.py) with
Python 3.10+. To repeat the transistor simulations use ngspice 45.2
and the same [model setup](../README.md#reproduce-the-curves).

```sh
python3 -B -m unittest discover -s surfing/cells
python3 -B surfing/cells/balanced/compare.py
```

Pass a variant name such as `resized` to rerun just that comparison.
The script writes each generated library, input deck, log and result
under `build/surfing/cells/balanced/`. Compare the JSON files against
the linked measurements above.
