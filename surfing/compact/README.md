# A smaller 2×2 tile with shared launchers

[The shortened design](cut2_psbuf_tt_480.json) delivered all six 40-bit
results at a 480 ps launch interval in connected TT ngspice. Each 64-bit
operand drives 16 unsigned 4×4 multiplications and four ten-bit sums.
The [cell inventory](../area/dense.json) gives **95,890.72 µm²** before
routing, 39.95% below the [shared-transmitter reference](../area/compact.json).
The 480 ps interval corresponds to 2.083 billion tile words per second
within the burst. Data at the transmitters comes from ideal voltage sources
in this comparison. The [loaded latch test](#drive-the-transmitters)
checks a separate input circuit.

## Measure the common read window

One external clock drives four twelve-tap chains. The first two inverter
pairs use 0.8 µm NMOS devices and the rest use 1.15 µm. The first tap
drives 16 transmitters per chain. Each transmitter has four dual-rail
outputs, each feeding two product gates. Later taps drive the physical
assist pins of the eleven data levels. The 40 asynchronous receivers all
drive 6 fF. Each row below uses one fixed read delay of 1,440 ps after
each root rising edge, including reads after the last clock pulse.

| TT at 1.8 V, 25 °C | Period | Read | Before / after read (ps) | TX lead (ps) | Product lead (ps) | pJ per tile word |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Keeper parity](tt_720.json) | 720 ps | 2T | 112.5 / 432.5 | 13.034 | −59.617 | 293.60 |
| [Keeper parity](tt_480.json) | 480 ps | 3T | 112.5 / 192.5 | 253.780 | 181.032 | 286.22 |
| [Pruned tree and gated relays](pruned_psbuf_tt_480.json) | 480 ps | 3T | 97.5 / 242.5 | 300.826 | 230.761 | 215.28 |
| [Also remove 60 final relays](cut2_psbuf_tt_480.json) | 480 ps | 3T | 97.5 / 112.5 | 175.354 | 105.208 | 211.66 |

The read window is the intersection of all 40 sampled 10/90% voltage
bands. The table takes the smallest interval on each side across all six
words. **All three 480 ps cases fail at 2T and 2½T** on the same raw
samples. No capture flop or setup requirement is included in these
windows. Energy integrates the simulated supply current over the entire
burst including initialization and drain, divided by six. It excludes
external source power and the area-only clock and register allowance.

TX lead compares the last of the 256 new transmitter pairs to the first
old result rail rising at half supply. Product lead substitutes the last
of the 256 new partial products. At 720 ps a new operand starts before
the previous result, but some new products arrive later. In the shortened
480 ps case at least 104 old arithmetic pulses stayed high throughout
each new launch interval. At least 40 additional arithmetic gates still
had to fire. These counts exclude relays.

The outputs in row-major order were four zeros, four 900s, four 123s,
then `504 540 552 468`, then `519 483 471 555` twice. The last launch
checks that a held operand still generates fresh pulses. The [measurement
code](run.py) checks the polarity and count on every data pair against
the graph and requires each pulse to reach 90% with both rails below
10% between words. It checks every timing leaf and the 10%, 50% and 90%
transition counts of every receiver. The [shortened trace](traces/cut2_psbuf_tt_480.json)
covers 7,344 data pulses and 6,192 timing-leaf pulses. Its smallest measured
overlap of the conducting parity inputs with the timing pulse was
125.205 ps. The [gated relays](../pseudo/README.md) had at least 131.539 ps
of common data and tap time. These TT observations do not bound other
input histories, corners or extracted wiring.

## Account for each area change

| Circuit | Data relays | Distribution inverters | Dummy load (fF) | Estimated area (µm²) |
| --- | ---: | ---: | ---: | ---: |
| [Two-XOR full adders](../optimized/README.md) | 572 | 600 | — | 159,671.89 |
| Three-input parity with keepers | 292 | 480 | 8,358.22 | 116,090.09 |
| Pruned distribution alone, inventory only | 292 | 224 | 1,951.97 | 108,873.17 |
| Pruned distribution and `psbuf` | 292 | 224 | 1,951.97 | 98,643.36 |
| Shorten final paths by up to two levels | 232 | 216 | 2,036.14 | 95,890.72 |

[Pruning](../tree/tree.py) replaces empty branches with input-capacitance
proxies. Active branch and leaf wires retain 25 µm of met4 and 10 µm of
met2 respectively. Each internal data rail has 1 fF of wire load and
each final rail has 3 fF. These lumped loads and the capacitance proxies
are modeling assumptions. The dummy loads are charged to area using
placed-site equivalents. The [area calculation](../area/compact.py) includes
64 transmitters, 40 receivers, the complete pulse distribution, a
2,082.00 µm² allowance for 104 boundary flip-flops and 138.88 µm² for
clock cells. It does not estimate a routed core footprint.

[Shortening](design.py) only removes identity relays after the final
arithmetic operation on a result bit. Bits 0–6 reach their receivers at
level 9, bit 7 at level 10, and bits 8–9 at level 11. The receivers
retain early results until the last carry settles. The extra dummy load
at those smaller levels costs 50.05 µm². Removing 60 relays and eight
distribution inverters still saves 2,752.64 µm² overall.

## Drive the transmitters

In all three 480 ps tile comparisons the ideal data ramp lasts 30 ps
and is centered 96 ps before the root edge. Across 164 bit changes, the
next ramp begins at least 22.023 ps after the previous launch pin falls
through 50% for the full tree and 19.849 ps after it for the pruned
tree. Relative to the later **10%** crossing these separations become
−10.369 and −12.384 ps. The ideal source therefore misses a conservative
full-swing input guard even though all transmitted words are correct.

The [standalone pilot](pilot.json) drives the first 16 transmitters from
transparent-low HD `dlxtn_1` latches through 1 fF of wire per bit. One
`clkbuf_4` drives each group of latches and another drives the entire
twelve-tap spine. Its first timing tree drives the 16 real TX4 cells.
Each of their 128 output rails drives 8 fF. The later timing leaves each
drive a 3 fF proxy. This pilot checks 384 transmitted pulses per run.
The external data and clock still have prescribed ramps at the cell inputs.

| Pilot | Root high / low (ps) | Root ramp (ps) | Latches per buffer | Latch / spine wire (fF) | TX pre / post (ps) | Smallest slack (ps) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| lp0 | 240 / 240 | 80 | 8 | 6 / 8 | 12.539 / 45.309 | −7.461 |
| lp1 | 225 / 255 | 80 | 8 | 6 / 8 | 30.577 / 30.763 | 4.763 |
| lp2 | 260 / 220 | 30 | 4 | 4 / 12 | 21.332 / 37.653 | 1.332 |
| lp3 | 260 / 220 | 30 | 4 | 3 / 13 | 25.819 / 31.101 | 5.101 |

The external data ramp is 80 ps long, centered 150 ps before the root
in lp0 and 165 ps before it otherwise. In lp1 the buffered latch clocks
had at least 239.731 ps of low time. External data was in the correct
10/90% band for at least 253.174 ps before, and 160.161 ps after, the
closing edge. Replicating this input circuit four times costs 1,051.01 µm²
for 64 latches and twelve clock buffers, replacing the launch portion
of the boundary allowance. See the [separate interface budget](../area/interface.py).

The [TT constraints](constraints.json) bound setup at 167 ps and clamp
negative hold to zero over the measured slew range. The low pulse
constraint uses the falling edge's 20–80% slew. With [clock uncertainty
and duration allowances](../sync/README.md), lp1 needs 193 ps external
setup, 26 ps hold and 212 ps minimum low time. Latch Q must stay within
10/90% from 20 ps before the timing leaf rises past 10% until 26 ps after
it falls below 10%. The [latch translation](launch.py) uses the
[reference bench](../reference/hd.py) model bins and diffusion proxy.
The latch uses regular 360 nm NFETs for its two pass devices because
the special NFET model is unavailable.

## Reproduce

Run from `wave-physical`. The first two commands read only archived data.

```sh
python3 -B surfing/compact/verify.py
python3 -B -m unittest discover -s surfing/compact
```

To repeat a connected run in a new build directory, choose `tt_720`,
`tt_480`, `pruned_psbuf_tt_480` or `cut2_psbuf_tt_480`. Use the
[SKY130 ngspice setup](../README.md). The first command writes raw
waveforms and measurements under `build/surfing/compact/<case>`.
The second regenerates measurements from the raw file. With `--save`
the script compares them against the previous measurements before
writing the summary and trace under `surfing/compact`.

```sh
python3 -B surfing/compact/run.py cut2_psbuf_tt_480 --simulate
python3 -B surfing/compact/run.py cut2_psbuf_tt_480
```

For the latch pilots use `--simulate` in a fresh build or omit it to
recheck existing raw samples. The constraints command needs
[`SKY130HD`](../../README.md) pointing to the reference Liberty files.

```sh
python3 -B surfing/compact/pilot.py --simulate
cmp build/surfing/compact/pilot.json surfing/compact/pilot.json
python3 -B surfing/compact/constraints.py | cmp - surfing/compact/constraints.json
```
