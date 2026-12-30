# Add two-bit words with extracted cells

A single root clock drives [the same three-level adder](../../arithmetic/README.md)
through four transmitters, a four-tap pulse chain and three storage
receivers. Every cell in [this circuit](connected.py) uses the
[Magic extraction](../../layout/README.md), including junction shapes
and internal coupling capacitors. The connections between cells still
use lumped loads. The [routed-wire experiment](../../extracted/README.md)
shows where that approximation can hide lost pulses.

## Read the stored sum

Each row covers all 16 operand pairs in the same order. The first tap
uses a shortened pulse for the transmitters. The remaining taps drive
four, four and three data gates. Every timing inverter pair uses
0.8 µm NMOS and 1.6 µm PMOS devices. The [results](results.json) use
a 50% duty cycle and 30 ps input clock edges. No transistor size
changes between corners.

| Process, voltage and temperature | Period (ps) | Common high interval (ps) | Q changes (ps) | Read at (ps) |
| --- | ---: | ---: | ---: | ---: |
| TT, 1.80 V, 25 °C | 475 | 503.06–607.53 | 608.84–664.55 | 950 |
| TT, 1.80 V, 25 °C | 400 | 528.80–601.79 | 622.01–691.10 | 800 |
| FF, 1.95 V, −40 °C | 300 | 323.58–379.95 | 384.38–422.62 | 600 |
| SS, 1.40 V, −40 °C | 1400 | 1561.76–1909.63 | 1956.80–2082.22 | 2800 |

Times start at the launching root rise. The common interval intersects
the sampled plateaus above 90% of supply on every active result rail.
Q times cover actual changes at half supply. The [adder checker](../../arithmetic/add2.py)
validates the pulses at every level, their input dependencies and every
change on Q. The receivers must hold all three bits within 10% of the
correct supply rail throughout ±20 ps around two periods after launch.
These points demonstrate finite streams at selected periods.

That read time matters. At 550 ps per launch in TT, all 16 sums were
correct at the center of the two-period read. For the second sum,
`3 + 3 = 6`, the high carry began to fall as the next word arrived.
The sample bracketing the right edge of the read interval was 1.599 V,
below the required 1.620 V. Shortening the period to 475 ps advances
the read relative to the next word.

## Check for overlapping words

At TT with a 400 ps period, all four active transmitter outputs of
word `n+1` overlap the three active result rails of word `n` by at
least **47.84 ps**. At SS with a 1400 ps period the minimum is
48.30 ps. These are intersections of seven pulse intervals at half
supply, across all 15 successive word pairs. The common overlap falls
to zero when replacing the transmitters with the next half adder's
sum and carry. The [longer schematic adder](../../arithmetic/README.md)
tests overlap deeper inside the arithmetic.

At TT with a 375 ps period, every center read still matched. The
middle result bit rose too late for the full read interval, reaching
only 1.596 V at the limiting sample. At 350 ps the second pulse on
the first arithmetic tap peaked at 1.471 V. Five of the 16 center
reads were wrong. Pulse amplitude and read timing both matter when
reducing the period.

## Limit the carry current

At TT and 475 ps, replacing the majority gate with its
[1.10 µm shared-footer version](../balanced/README.md) reduced the
range of carry output rise times across words from 32.20 to 28.62 ps.
It also delayed that carry, shrinking the common result interval from
104.47 to 93.28 ps. Both circuits passed the receiver check. The
isolated speed interval alone would miss that tradeoff.

The original circuit uses six buffers, three XOR gates, one AND and
one majority. The timing chain includes 16 inverters and four shapers.
Together with the transmitters and receivers these occupy **1,521.46 µm²**
of [drawn cells](../../layout/README.md#dimensions-and-connections)
and use 500 MOS devices counting parallel fingers separately. With the
footer those totals rise to 1,526.46 µm² and 502 devices. The sums omit
wiring, whitespace and the last tap's ideal 5 fF balancing capacitor.

Internal rails and timing nets have 1 fF wire loads. Result rails see
a receiver input and 3 fF. Each Q drives 6 fF. The supply is ideal.
For example, TT output pulses reach −0.046 and 1.892 V on a 1.80 V
supply. The experiment does not establish supply or reliability limits.

## Vary the launch phase

Repeat `3 + 1` four times at TT with 475 ps spacing. On the four
transmitters only, shift every threshold magnitude by −50 mV in
one run and +50 mV in the other. The extracted MOS devices use
BSIM4 `delvto` with opposite signs for NMOS and PMOS. This changes
the pulse shape as well as its arrival time. All other devices
retain their nominal thresholds.

For each bit and launch, subtract the two rise times at half supply.
The table shows the largest absolute difference in each row of logic,
including both initial and repeated launches. The control keeps the
timing chain and transmitter tap active while grounding the eleven
logic `fast` pins. That removes their loads from the last three taps,
so each case reports its own measured input spread.

| Timing assistance | Four transmitter outputs (ps) | After first level (ps) | After second level (ps) | Three result bits (ps) |
| --- | ---: | ---: | ---: | ---: |
| Enabled | 11.988 | 11.984 | 8.031 | 5.024 |
| Grounded | 12.322 | 14.726 | 14.784 | 14.782 |

All four streams produced four stored sums of `100`. Reducing the
maximum timestep from 3.731 to 0.93275 ps gave output differences of
5.035 ps with assistance and 14.802 ps without it. The spread describes
a deterministic launch perturbation on one carry pattern. It does not
give a yield or a bound on independent device mismatch.

## Reproduce

Run the [offline tests](test_connected.py) from `wave-physical` with
Python 3.10+. They rebuild the decks, count the [layout footprints](../../layout/results.json)
and check the saved [receiver and pulse measurements](results.json).

```sh
python3 -B -m unittest discover -s surfing/cells/extracted
```

The transients use ngspice 45.2 with KLU and the
[pinned SKY130 models](../../README.md#reproduce). Run all cases or
pass a name such as `tt` to simulate just one. The decks, logs,
binary samples and JSON go to `build/surfing/cells/extracted/`.
The script expects the three failures described above at 550,
375 and 350 ps and exits with an error if the outcomes change.

```sh
python3 -B surfing/cells/extracted/connected.py
cmp surfing/cells/extracted/results.json build/surfing/cells/extracted/results.json
```

`--review` repeats the measurements on existing decks and samples.
Each case records a deck hash, a hash of the binary samples without
the ngspice timestamp and the rise time of every logic output relative
to its root. A different simulator build can change the sample hash.
