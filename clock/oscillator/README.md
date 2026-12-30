# Drive the compact tile with a selectable ring oscillator

[The circuit](source.py) turns a two-bit request into clock pulses using
SKY130 HD transistors. The request comes from the
[archived controller run](../../../wave-lab/reports/calibration/tile_cm3100/ocv/measured.json).
The [timing check](screen.py) compares the actual high, low and full periods
to the [routed tile](../../../wave-lab/reports/calibration/README.md) and
[bridge](../README.md).

**One delay cell and taps at inverters 14, 16 and 18** produced 221
complete gated pulses inside the nominal timing windows. This
[adjusted circuit](adjusted/results.json) uses the same extracted
cell models and the same wiring estimates at all three corners.
Only the stored code changes the selected path. The tile, clock
bridge and controller are outside the transistor simulation.

| Corner | Code | Pulses | Gated period (ps) | High duty (%) | Minimum setup / hold (ps) |
| --- | ---: | ---: | ---: | ---: | ---: |
| [TT](adjusted/tt.json) | 2 | 74 | 3124.821–3150.213 | 53.26–53.64 | 579 / 498 |
| [FF](adjusted/ff.json) | 1 | 74 | 1889.134–1960.687 | 52.79–54.53 | 133 / 307 |
| [SS](adjusted/ss.json) | 3 | 73 | 12374.295–12388.127 | 53.85–53.89 | 1669 / 869 |

The first gated pulse matters. At FF the gate request preceded the next
raw clock rise by only 41.631 ps. The delay from that rise to the gated
rise was 185.259 ps, then 113.620 ps on the next pulse. The first period
was 1889.134 ps. All later periods were 1960.401–1960.687 ps.

These are static checks on observed edges at the tile clock port.
The adjusted SS 20–80% rise and fall times reached 316.896 and
228.950 ps. The screen uses the original tile timing at 100 ps input
slew. With [±5% data delay and 20 ps extra skew](../../../wave-lab/reports/calibration/oscillator/gds.json),
TT passes. FF misses setup by 71.365 ps on the first two periods and
SS misses the directional pulse screen by 95.386 ps.
See the [clock replay study](../../../wave-lab/reports/calibration/oscillator/README.md)
for the separate gate tests on the **schematic** source. Only the
controller-selected requests were tested on the adjusted circuit.

## What the cell layouts change

On the first circuit, every schematic pulse clears the timing screen.
Adding cell-internal capacitance and extracted junction geometry slows
the ring enough to break next-wave hold at **all three corners**. Moving
the taps to 2 / 4 / 10 restores TT and FF. SS still runs too slowly.

The table compares the legal window with measured periods in ps,
rounded to the nearest ps. Each source column keeps the same circuit
at all three corners.

| Corner and request | Tile window | Schematic 10 / 12 / 16 | GDS 10 / 12 / 16 | GDS 2 / 4 / 10 |
| --- | ---: | ---: | ---: | ---: |
| TT, code 2 | 2848–3648 | 3114–3116 | 3945 | 3271 |
| FF, code 1 | 1859–2268 | 1976–1980 | 2501 | 2069 |
| SS, code 3 | 11544–13257 | 12658–12693 | 16610–16614 | 14824–14847 |

The [measurements](results.json) include the 74 / 73 / 71 gated pulses in
the long schematic bursts, plus four or five gated pulses for each GDS
point in this table. The [CAE gate replay](../../../wave-lab/reports/calibration/oscillator/README.md)
used all schematic crossings. The static screen here holds the tile
timing inputs fixed, including the assumed 100 ps root transition.
At SS the longest measured gated rise and fall took 303 and 206 ps
between the Liberty thresholds. Different edge shapes can change the
clock-tree delays.

The 10 / 12 / 16 source contains 45 cells with 222 MOS fingers.
Its 220.21 µm² cell footprint includes the code latches and the tile
gate. With the [standalone calibration circuits](../../../wave-lab/reports/calibration/README.md#clock-and-area-accounting),
the total is about 13,801 µm² before adding source routing and lock
logic. The original pipeline is 13,661 µm². The 2 / 4 / 10 circuit has
six fewer inverters and uses 190.18 µm². The final 14 / 16 / 18
circuit replaces one delay cell with two inverters of the same total
area, keeping the 220.21 µm² footprint across 46 cells.

## Try the other codes

In a separate restart test, program each of the two other valid codes,
then 0, then the controller's request. Stop and park between writes.
Code 0 produced no pulses. All nine schematic combinations passed the
nominal timing screen, with steadily increasing periods. The shortest
SS period at code 1 left just 61 ps to the lower bound.

| Schematic periods (ps) | Code 1 | Code 2 | Code 3 |
| --- | ---: | ---: | ---: |
| TT | 3031–3032 | 3114–3116 | 3361–3363 |
| FF | 1976–1980 | 2032–2033 | 2195–2196 |
| SS | 11605–11606 | 11905–11931 | 12662–12694 |

A single code produces different periods as the device delays change.
This result leaves the selector in the feedback loop. Removing it would
change the period. The [fixed ring](../../pvt/replica/ring.v) has a
different feedback path and a [separate route](../../pvt/replica/layout.py).
Its interconnect measurements do not apply to this selectable source.

## Change the source independently of the tile

The [sensitivity tests](diagnostics.json) keep the SS tile at its
nominal timing and the source at code 3. The two supply tests change
the entire oscillator deck, including its clock input loads, from
1.400 V to 1.372 or 1.428 V. The threshold tests change `delvto` only
on the 40 NFETs in the two delay cells and sixteen inverters.

| Schematic perturbation | Period range (ps) | Mean period change | Nominal tile screen |
| --- | ---: | ---: | --- |
| Supply −2% | 14249–14253 | +12.41% | Hold misses by 996 ps |
| Supply +2% | 11344–11378 | −10.36% | Setup misses by 378 ps |
| NFET threshold −25 mV | 12415–12445 | −1.97% | Pass |
| NFET threshold +25 mV | 12919–12937 | +1.96% | Pass |

These are separate constant biases across short bursts. An oscillator
and tile on a common changing rail can both speed up or slow down.
Their joint response is outside this comparison.

## Program and start the clock

1. With the clock parked, raise `write` and present the two bits. Two NAND
   latches store the request when `write` falls. The test returns the
   input pins to zero before raising `enable`. It checks the latch
   outputs and all three decoded select lines throughout the run.
2. Raising `enable` starts the ring. In the first circuit a NAND drives two `dlygate4sd3_1`
   cells in series, followed by 16 `clkinv_2` inverters. Codes 1, 2 and 3
   feed tap 10, 12 or 16 back to the NAND through a selector. Each even
   tap gives an inverting loop. Code 0 holds the feedback low.
3. The buffered `raw` clock drives the bridge load. The `gate` input
   admits pulses to the separate `gated` tile clock. Each command has a
   latch that opens during the low phase of its clock. Close the tile gate
   after drain, then stop the oscillator. Keep the request fixed until
   the oscillator parks.

The test drives these commands directly. It waits 4 ns from the end of
the write to enable. It opens the gate after another four scheduling
intervals and closes it 72 intervals later for the long bursts. It drops
enable two intervals after closing the gate. The 3,200 / 2,000 / 12,500 ps
scheduling intervals at TT / FF / SS determine how long the bench holds
these controls. The ring generates every clock edge, so the pulse count
depends on its oscillation period. The bench omits the reference-clock
sequencer, bridge reset clocks, drain logic and lock detector. Testing
specific command phases cannot establish safe asynchronous shutdown.

## Measure the source and its loads

* The [HD converter](../../surfing/reference/README.md#model-the-cells-and-wires)
  uses BSIM4 device models with mismatch disabled. The schematic cells
  estimate source and drain geometry and omit internal wiring. A second
  set of runs uses [GDS extraction](../../pvt/cellrc/extract.py) for all
  source cells and both receiving clock buffers. Each oscillator net
  has an assumed 1 fF wire load before the two output ports. Both models
  use the same lumped loads and ideal supply.
* The raw and gated ports drive `clkbuf_4` inputs with 3.3314 and
  35.7554 fF of wire capacitance from the two SPEFs. The tile port also
  has a 0.68 fF diode. The first buffer outputs see their 3.64655 and
  69.65 fF wire loads plus 3 fF per downstream clock buffer, two on the
  bridge and eight on the tile. The model ends there and omits three
  diode loads on the second tile net. It omits wire resistance and
  coupling to active signals.
* The [measurement](measure.py) interpolates 50% crossings and records
  [TT](tt.json), [FF](ff.json) and [SS](ss.json) timestamps in integer
  femtoseconds from simulation time zero. Every pulse must reach 90%
  and return below 10%. Each gated pulse must match the corresponding
  raw pulse in an uninterrupted sequence. Slew uses the 20–80% and
  10–90% intervals. The timestep limits are 15 / 10 / 55 ps. The spread
  in simulated periods includes numerical effects and does not measure
  random jitter.
* The screen uses the shortest sum of **two consecutive periods** for
  setup, the longest single period for next-wave hold and the shortest
  for internal separation and the conservative whole-ps directional
  limit. Each half-cycle must meet half the corresponding 50%-duty
  period floor, including the edge delay difference in the clock tree.
  The bridge checks use its nominal single-cycle period and pulse limits.
  Existing STA uncertainty is included once. The test adds no assumed
  source error to the observed durations.

## Reproduce the measurements

Run the offline checks from `wave-physical` with Python 3.10+ and the
sibling checkouts. The screen recomputes the timing limits, replays
the saved crossings and verifies the source, circuit and result hashes.

```sh
python3 -B clock/oscillator/screen.py --adjusted
python3 -B clock/oscillator/screen.py
python3 -B -m unittest discover -s clock/oscillator
```

Each screen prints three lines of pulse counts and period ranges,
followed by the results path. If the original bridge and trial routes are
present, `python3 -B clock/oscillator/loads.py` verifies their hashes and
checks both receiver loads against the SPEFs.

For a fresh run, install ngspice with KLU. The first simulation downloads
the pinned HD models into `build/surfing/` if they are missing.

```sh
nice -n 12 python3 -B clock/oscillator/screen.py --run --adjusted
nice -n 12 python3 -B clock/oscillator/screen.py --run
```

Each command runs one simulation at a time and refreshes decks, logs and raw
traces under `build/clock/oscillator/<corner>_<case>/`. Use `--collect`
instead of `--run` to repeat the measurements on those existing traces.
Both modes write the resulting archive under
`build/clock/oscillator/archive/`. Raw files contain a timestamp and
logs contain runtime statistics, so their hashes identify one run.
Compare the measured edges, slacks and model hashes across runs.
