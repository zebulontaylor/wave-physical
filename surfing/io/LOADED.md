# Drive the receiver from a final gate

[The replay](loaded.py) drives a real `sbuf` or `sxor` with its input
rails and local assist pin from the four-word dot-product transient.
Each output rail drives a 3 fF wire and a receiver. The static bit drives
6 fF. Separate copies of the gate feed [the original](io.spice) and
[the revised](sense2.spice) receivers so their loads can affect the
pulse shape. The two copies share the input voltage sources. They
cannot change the upstream waveforms. The extracted cases include
cell capacitances from [the layout library](../layout/README.md).

The [input samples](terminal_inputs.json) preserve the original
piecewise-linear voltages to within 1 mV at every source sample.
Each trial checks the rail sequence against the corresponding bit of
the unsigned dot product. The rail must rise in the second period
after launch and return to zero, with at least a 90% peak. The
receiver must retain the correct output until the sample at two
periods. Settlement and contamination use the same voltage bands as
the [aperture tests](APERTURE.md). A static output that happens to
match an expected repeated bit cannot compensate for a missing pulse.

The [measured-pulse replay](loaded.json) checks a terminal buffer
and XOR at each corner. All four TT and SS pairs pass with both
receivers, as does the FF buffer. The FF XOR misses two pulses and
samples `0011` instead of `0110` with either receiver. Both the
schematic and the extracted circuits reproduce the [original FF
failure](../tile/dot4_ff.json).

## Replay individual timing failures

[The timing study](witness.py) uses [selected inputs](stress_inputs.json)
from [three variation cases](../../../wave-eda/surfing/variation/witness.json).
The recorded input times and widths determine half-supply crossings.
Each active operand uses the first measured negative-rail pulse from
the corresponding final gate of the dot product. The assist pin uses
the measured first assist pulse. Only the top of each waveform above
80% is resized. Each inactive rail stays low. The study uses the
estimated assist width with the specified timing shift and verifies
crossing times within 0.001 ps in the source waveform.

The table IDs refer to the tile graph. The terminal circuit uses
gate 474 of the dot product for the tile XOR and 483 for the buffer.
Local transistor models remain at the stated corner. The incoming
signals reflect the variation scenario. This separates input timing
from any additional variation of the receiving stage.

All three selected frame sequences produce repeated zeroes. A second
trial inverts one input during the preceding frame to force a high
stored bit before the target zero. For target launch 0, this adds a
synthetic prior frame at the same interval. Both tests check the
physical pulse. The forced transition also exposes the time the
latch needs to change. The primary sample is two periods after launch.
`sampled_plus300` reports a second observation 300 ps later.

### Sensitivity at the final gate

The [nominal replay](witness.json) tests schematic and extracted
devices. The [local threshold shift](local.py) adds 25 mV to the
threshold magnitudes of all devices in both extracted final gates
and both receivers. It checks the offset on all 96 transistors for
the two XOR paths or all 88 for the two buffer paths. This is a
separate disturbance. It has no calibrated equivalence to the 5%
change in the event model.

The [shifted measurements](local.json) and nominal measurements below
use extracted cells. Entries give the time in ps from the target
high-to-low transition entering its final band until the two-period
sample. Positive values are the time available for sampler setup.
These companion sequences alter the preceding frame. The original
SS sequences keep the zero already stored and pass in both cases.

| Case | Launch | Gate | Original | Revised | Original with shift | Revised with shift |
| --- | ---: | --- | ---: | ---: | ---: | ---: |
| SS 2450 ps differential +5% | 0 | XOR 1740 | 237.119 | 312.684 | 156.664 | 240.586 |
| SS 2450 ps common +5% | 410 | Buffer 1752 | 18.174 | 97.012 | −64.612 | 21.739 |

With the local shift, the original buffer path samples `xx0` at two
periods and `100` 300 ps later. The revised path samples `100` at
both times. These checks apply to the selected arrivals and shapes.
Keep the model's original failures in its stress statistics.

At FF 550 ps, differential −5%, launch 10 of XOR 1740 fails the
90% pulse test in extraction. The target pulse reaches 62.80% and
62.23% of supply with the original and revised receivers respectively.
Both return `000` on the repeated-zero frames. After the local shift
the peaks fall to 52.81% and 52.21%. With a preceding high result,
the original returns `110` and the revised returns `100`. The weak
rail still fails in both circuits. The unshifted schematic passes
both the pulse and static tests.

## Reproduce

From `wave-physical` with [ngspice and the pinned SKY130 models](../README.md#reproduce),
run the following commands.

```sh
python3 -B surfing/io/loaded.py
cmp surfing/io/loaded.json build/surfing/io/loaded/loaded.json
python3 -B surfing/io/witness.py
cmp surfing/io/witness.json build/surfing/io/loaded/witness.json
python3 -B surfing/io/local.py
cmp surfing/io/local.json build/surfing/io/loaded/local.json
```

Add `--extract` to `loaded.py` to compare with the raw dot transients
or `--check` to `witness.py` to compare with the `wave-eda` timing
cases. The scripts share the
`build/surfing/io/loaded/` directory. Run them sequentially.
