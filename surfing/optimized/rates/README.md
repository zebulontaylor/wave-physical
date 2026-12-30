# Faster launches in the 2×2 tile

The [same 1,524 gates and four timing chains](../README.md) compute four
unsigned dot products from a new 64-bit word on each launch. Each dot
uses four 4-bit multiplications. There are no registers between logic
levels. Each transmitter feeds four dual-rail outputs, each with two
product gates. The rate trials change the root clock period and the
read time. The centered trials also change the input phase. Device
sizes, rail loads, tap assignments and input slew stay fixed. One
additional 400 ps run selects words from the long fitted stream.

## Center the input transition between launch pulses

The [centered TT run](fanout_tt_tile_taper_wn1.15_460ps_d41.json)
launches a tile every **460 ps** at 1.8 V and 25 °C. That corresponds
to 2.174 billion tiles or 8.696 billion four-term dot products per
second in this six-word burst. Each 40-bit result was valid at 3½T,
1,610 ps after its root edge, with 102.5 ps of settled data before
and 212.5 ps after. The earlier 2T and 3T reads failed. The supply
integral was 388.96 pJ per launch, including startup and drain.

The 30 ps input transition was originally centered 92 ps before the
root clock edge. In that run the smallest clearance after the previous
launch leaf fell below 10% was −25.898 ps. The smallest clearance before
the new leaf rose above 10% was 240.919 ps. Moving the transition
133 ps later nearly equalizes these two margins. The centered run
changes only the input waveforms. Their midpoints are 41 ps after
each root edge. Across 164 changed bits, the minimum clearances were
106.621 and 107.921 ps.

All four opportunities for three simultaneous words showed the last
new transmitter edge before any result from two words back. The
smallest lead was 21.912 ps. For example, the fourth word entered
between 1,880.311 and 1,884.374 ps. Gate 1649 still held the second
word high on its true rail, and gate 1213 held the third word high on
its false rail. Another eight gates had yet to fire on the second word
and 156 on the third. The [trace](../traces/fanout_tt_tile_taper_wn1.15_460ps_d41.json)
records both gate witnesses at each boundary.

The [centered replay](tt460_d41/replay.json) uses the six measured
local timing pulses for every logic gate and the measured delay and
width of each transmitter pair averaged separately for each polarity.
It repeats the final timing trajectory after six words. All 10,240
directed and random words passed with 7.598 ps minimum estimated
recovery margin and all 10,238 three-word leads positive, down to
7.170 ps. The 324-word adjacent-pair stream also passed. This model
extrapolates from the nominal six-word analog run. It does not give a
guarantee under variation.

See the [output buffer probe](../recovery/README.md) for the time spent
returning low, releasing reset and waiting for the next input.

## Test a shorter 400 ps period

With the input midpoint at +70 ps, the [400 ps tile](fanout_tt_tile_taper_wn1.15_400ps_d70.json)
stored all six results at 4T. The earlier 2T, 3T and 3½T reads failed.
The smallest settled intervals were 97.5 ps before the read and 157.5 ps
after. The latest new transmitter pulse preceded every output from
two words earlier by at least 139.864 ps. This burst corresponds to
2.5 billion tiles per second and used 368.53 pJ per launch.

The 30 ps input ramps cleared both neighboring launch pulses by at
least 77.653 ps at 10% of supply. The actual transmitter leaves rose at
half supply 197.128 to 199.044 ps after the root. An isolated timing
chain with different leaf loads failed its half-period check at 400 ps.
The connected tile uses the measured edges of its own 64 launch leaves.

The [fitted replay](tt400_d70/replay.json) **rejects this period**.
Only 64 of 10,240 directed and random launches pass all timing checks.
There are 970,001 recovery warnings, beginning at gate 512 on launch 1.
Gate 1779 has the smallest margin, −50.929 ps on launch 8402. The
adjacent-pair stream passes 11 of 324 launches. The model continues
propagating pulses after a warning and produces the expected output bits.
Those values cannot establish correct behavior after a timing violation.
The six-word transistor run itself triggers a −21.413 ps warning when
the same table is applied to the measured inputs of majority gate 1664.

The [directed transistor run](fanout_tt_tile_taper_wn1.15_400ps_d70_stress.json)
keeps the same circuit, timing and loads. It launches words 0, 1, 8400,
8401, 8402 and 8403 from the fitted stream. That sequence includes
the first and worst warning transitions, with the preceding and
following words around the second pair. It omits the long history
between the two pairs. All six 40-bit results matched at 4T, with
102.5 ps of settled time before and 162.5 ps after the read. The
earlier reads failed. The smallest lead over the result two words
back was 140.006 ps. All 195 input changes cleared both neighboring
pulses by at least 77.653 ps.

On words 8401 to 8402, the measured triggers give a −47.970 ps table
margin at gate 1710, the majority gate driving output buffer 1779.
The [internal reset measurements](../recovery/README.md) compare
that warning with the analog state of the gates. These short sequences
alone cannot qualify a continuous 400 ps stream.

## Read the stored outputs with the original input phase

A read at 3T checks the 40 asynchronous receiver outputs three periods
after the launch. At 3½T the read is at the phase of the falling edge
of a 50% duty clock. A 3¼T read uses a separate ideal +T/4 phase.
Each read uses the same offset for all 40 bits and all six launches.
These are observations of simulated voltages. The circuit has no sampling
clock at its receivers, and the read schedule extends past the end of the
six root pulses for the last words.

All six words matched at each read below. The lead compares the latest
new input rail's rise with the preceding word's earliest result rise.
Energy divides the supply integral over the burst by six. It includes
startup and drain, with ideal clock and data sources outside the integral.

| Corner | Period (ps) | Read | Lead (ps) | Settled before / after (ps) | Energy (pJ/launch) |
| --- | ---: | ---: | ---: | ---: | ---: |
| [TT](fanout_tt_tile_taper_wn1.15_520ps.json) | 520 | 3T | 422.366 | 52.5 / 322.5 | 398.17 |
| [TT](fanout_tt_tile_taper_wn1.15_480ps.json) | 480 | 3½T | 462.795 | 172.5 / 162.5 | 391.61 |
| [TT](fanout_tt_tile_taper_wn1.15_460ps.json) | 460 | 3½T | 482.127 | 102.5 / 212.5 | 387.16 |
| [TT](fanout_tt_tile_taper_wn1.15_450ps.json) | 450 | 3½T | 491.708 | 67.5 / 237.5 | 384.59 |
| [FF](fanout_ff_tile_taper_wn1.15_330ps.json) | 330 | 3T | 256.630 | 46.5 / 187.5 | 454.58 |
| [SS](fanout_ss_tile_taper_wn1.15_1600ps.json) | 1,600 | 3T | 1,382.274 | 152 / 1,004 | 309.80 |

These settings center each input transition one fifth of a period
before its root clock edge. The [full tile traces](input_margins.json)
show when the preceding local launch pulse fell below 10% of supply
relative to the start of that transition. The minimum clearance was
21.963 ps at TT 520 ps, 3.111 ps at FF and 122.804 ps at SS. The
input ramp started before that crossing by 10.369 ps at TT 480 ps,
25.898 ps at 460 ps and 33.825 ps at 450 ps. This overlap matters even
when the receiver stores the correct word.

At 460 ps, the last new input rose 21.833 to 35.454 ps before the
earliest result **two words back**. For all four such boundaries, 24
to 28 arithmetic gates still carried that older word throughout the
new input rises, and 4 to 8 more had yet to fire. Another 148 to 158
arithmetic gates still carried the intervening word. See `three_words`
in the [460 ps trace](../traces/fanout_tt_tile_taper_wn1.15_460ps.json)
for the simultaneous pulse witnesses. At 480 ps the oldest output
already started 3.485 to 17.412 ps before the latest new input rose.

At TT, [520 ps](fanout_tt_tile_taper_wn1.15_520ps.json) leaves 52.5 ps
of settled data before the 3T read and 322.5 ps after. A 2T read fails.
At [480 ps](fanout_tt_tile_taper_wn1.15_480ps.json), both 2T and 3T
reads fail. Delaying the 3T read by 120 ps preserves the same 1,560 ps
latency as the 520 ps case and passes with 52.5 ps before and 282.5 ps
after. At the falling-edge phase the margins grow more even at 172.5 ps
before and 162.5 ps after. Each reported margin is the minimum sampled
10/90% interval across the full burst.

The [measurement](../rates.py) checks every physical data and timing
pair, including launch identity, return to zero, inactive rail voltage
and the number and height of pulses. The [gate checks](../assessment.py)
use the latest enabling input, or the second agreeing input for majority
gates. They measure how long the enabling inputs and local assist are
high together. They also compare the measured triggers with
[characterized](../../fitted/) overlap and recovery requirements.
Those last two margins are estimates based on cell tables. The
waveforms directly show the reset gap on the rails.

## Check longer sequences

The [replay](../replay.py) uses a separate loaded 15-tap chain and TX4
transmitter test at each period. It uses the actual measured timing
leaf insertions, repeats the last trajectory after four launches, and
applies the mean TX4 delay and width to the input rails. The
[fitted gate model](../../../../wave-eda/surfing/native/README.md)
checks 10,240 directed and pseudorandom launches, then 324 launches
covering all 27,888 ordered adjacent operand pairs at the 1,524 gates.
The table gives minima over the longer stream. Setup and hold use
the receiver's characterized settling and contamination delays.

| Corner | Period (ps) | Read | Valid launches | Input overlap margin (ps) | Recovery margin (ps) | Setup (ps) | Hold (ps) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [TT](tt520/replay.json) | 520 | 3T | 10,240 | 38.01 | 67.22 | 46.71 | 296.35 |
| [TT](tt480/replay.json) | 480 | 3¼T | 10,240 | 37.63 | 26.68 | 46.03 | 256.46 |
| [TT](tt480/replay.json) | 480 | 3½T | 10,240 | 37.63 | 26.68 | 166.03 | 136.46 |
| [TT](tt460/replay.json) | 460 | 3½T | 10,240 | 38.03 | 7.34 | 97.57 | 185.67 |
| [TT](tt450/replay.json) | 450 | 3½T | 10,179 | 38.24 | −2.33 | 63.37 | 210.26 |
| [FF](ff330/replay.json) | 330 | 3T | 10,240 | 19.99 | 34.87 | 35.60 | 171.23 |
| [SS](ss1600/replay.json) | 1,600 | 3T | 10,240 | 102.78 | 112.59 | 121.67 | 922.45 |

At TT 450 ps the model rejects 64 recovery checks across 61 launches.
The first warning is gate 1779 on launch 203, counting from zero.
The model continues propagating the nominal pulses for diagnosis.
Its output bits still match even though the timing check failed.
The 324-word stream passes at every listed setting. Neither stream
models arbitrary wire loads, device variation or random clock jitter.

## Check the input transition

The [TX4 bank](launch_window.json) drives 16 partial products with four
shared transmitters. Each binary input change lasts 30 ps and its
midpoint is one fifth of a period before the next root edge. For every
changing bit, compare that midpoint with the previous local launch
pulse's falling half-supply crossing.

At TT 460 ps the measured launch leaves rose 198.108 to 198.933 ps
after the ideal root. The data midpoint followed the falling edge by at
least 21.340 ps. The start of the input slew therefore had just 6.340 ps
of clearance. At 450 ps the midpoint had 13.135 ps of clearance and the
slew began 1.865 ps before that edge. The ranges reflect deterministic
differences between launches and pins under the same clock.

At 430, 420 and 400 ps the data midpoint arrived 2.784, 9.062 and
22.441 ps early in the worst case. The input timing test rejected
these settings even though the rail pulse tests passed. At 360 ps,
24 rails also failed the pulse checks. The first pulse on `u0_0f`
peaked at 1.60973 V against the required 1.62 V. At 400 and 360 ps the
separate timing-chain test rejected a leaf delay beyond half a period.
The TX4 bank has its own clock and was measured independently.

## Reproduce

From `wave-physical`, follow the [transistor setup](../../README.md#reproduce).
For the offline long-stream checks, build the native replay once with
`make -C ../wave-eda/surfing/native` and run
`python3 -B surfing/optimized/replay.py`. It compares generated results
with the stored launches, margins and hash records, including the
expected 450 ps failures.

To regenerate the TT 460 ps case, run the following commands one at
a time. The first measures the timing chain and TX4. The second runs
the entire connected circuit. The third reopens the raw waveform,
compares every measurement with the run report and saves the compact
summary plus the [receiver and transmitter edges](../traces/).

```sh
python3 -B surfing/optimized/screen.py --corner tt 460
python3 -B surfing/optimized/rates.py --corner tt 460
python3 -B surfing/optimized/rates.py --corner tt 460 --save
```

Use the same commands with each listed corner and period. Build
files go to `build/surfing/optimized-screen-CORNER-PERIOD/` and
`build/surfing/optimized/rates/CORNER/PERIODps/`. To refresh all
six fitted cases after generating the screens, run
`python3 -B surfing/optimized/replay.py --capture`.

To reproduce the centered case, run the connected circuit and
archive the measurements before replaying the longer streams.

```sh
python3 -B surfing/optimized/rates.py 460 --centered
python3 -B surfing/optimized/rates.py 460 --centered --save
python3 -B surfing/optimized/centered.py --capture
python3 -B surfing/optimized/centered.py
```

The last command checks the saved fitted replay against a fresh
calculation using the [local timing leaves](tt460_d41/leaves.json).

To reproduce the 400 ps stress test, run the following commands.
The fitted replay saves its measurements and exits nonzero on the
first rejected stream. Without `--capture` it compares that failure
with the saved result before returning nonzero.

```sh
python3 -B surfing/optimized/rates.py 400 --centered
python3 -B surfing/optimized/rates.py 400 --centered --save
python3 -B surfing/optimized/centered.py --period 400 --capture
```

Add `--directed` to both `rates.py` commands for the [selected
words](../stress.py). This stores a separate trace under
`build/surfing/optimized/rates/tt/400ps_d70_stress/`.

For the input limits run `screen.py` at TT 430, 420, 400 and 360 ps.
Each of those four commands should return nonzero. Once their raw
traces and the four TT rate screens are present, run
`python3 -B surfing/optimized/launch_window.py`. Check the archived
measurements with `python3 -B surfing/optimized/archive.py` and
`python3 -B -m unittest discover -s surfing/optimized`.
With the six full tile transients and the [three slower controls](../README.md)
available, run `python3 -B surfing/optimized/launch_window.py --tiles`
to regenerate the full-tile input margins.
