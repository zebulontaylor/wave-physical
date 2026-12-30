# Backwards GasP timing chain

A rising clock edge injects a token into the first link. Neighboring
[transistor stages](gasp.spice) pass it along and produce one local
`fast` pulse per stage. The circuit follows [Winters and Greenstreet,
Fig. 12](https://www.cs.ubc.ca/~mrg/mypapers/micro03.pdf#page=10) with
SKY130 device sizes, an input edge detector and an always-ready drain.

Each link has one shared state wire. A high wire means full. A stage
fires when its upstream wire is full and its downstream wire is empty.
The falling NAND output turns on a PMOS that fills the downstream link.
Two inverters independently drive the local assist output and an NMOS
that empties the upstream link. Either state change can end the pulse.
A 1 fF lumped capacitance models each link wire. The active-high reset
empties all links, and a weak NMOS stack holds each empty wire low.
A full link stores charge until its neighbor clears it.

The [clock-fed chain](../pulses/README.md) derives a pulse from two
delayed clock edges. GasP waits for an empty destination. This
prevents a stage from sending into a full link. The domino
data path continues evaluating during a wait, and the input injector
does not observe a ready signal. Reserve space before launch and keep the
drain ready throughout the burst.

## Two-bit adder

[The sweep](run.py) keeps the [extended adder](../arithmetic/README.md),
including seven relay stages, and replaces its timing circuit. With
transistor ports the first tap drives four transmitters. Ten further
taps drive 39 dual-rail gates. The three result pulses set or reset
receiver latches. Each test starts with empty links, low rails and
cleared receivers. It includes the final drain.

Two GasP circuits exercise different internal rail loads. The 5 fF
circuit uses the same 2.9 µm output inverter NMOS on all taps. With 1 fF
per internal rail, the `matched` version narrows ten inverters to 1.4 µm
and leaves the transmitter driver unchanged. The PMOS width is twice
the NMOS width. The smaller gate load speeds up the NAND and the
forward timing path. At TT, with launches 550 ps apart, the last
tap rises 828–831 ps after its root edge. The original sizing takes
939–960 ps at the same load and misses the 20 ps receiver guard.

The [stored-result checks](../arithmetic/README.md#check-the-stored-results)
test all 16 input combinations. Static data changes a quarter period
before the root edge. All 22 receiver transitions must follow the
corresponding result pulses. Each stored bit must remain within 10% of
its expected level through a ±20 ps interval centered two periods after
launch. The two samples bracketing the interval are included.

With 5 fF per internal rail all 16 sums passed at each of these
operating points. The maximum timesteps are 4, 3 and 8 ps respectively.
The minimum overlap is the simultaneous high time of all three
previous result bits and the next half adder's sum and carry.
Every time in the table is in ps. Each delay is relative to the
corresponding root edge.

| Corner | Period | Hop between taps | Local pulse width | Q change delay | Minimum overlap |
| --- | ---: | ---: | ---: | ---: | ---: |
| TT, 1.80 V, 25 °C | 650 | 71.2–85.8 | 185.5–212.0 | 1109.9–1154.0 | 129.8 |
| FF, 1.95 V, −40 °C | 425 | 44.2–53.0 | 119.6–138.3 | 684.8–709.3 | 84.1 |
| SS, 1.40 V, −40 °C | 1950 | 214.6–262.7 | 768.4–845.2 | 3491.4–3617.9 | 411.7 |

At 420 ps the five-word TT test retains one full timing pulse per
tap and launch but has no common 90% result window. Several Q bits
are still low when the second sum should read six. These periods are
individual probes. The sweep does not find the fastest safe clock.

### Shift the input pulses

For a separate phase test, replace the transmitters with ideal pulsed
dual-rail inputs and drive 6 fF on each result rail. Launch `3 + 1` four
times, advancing the second launch and delaying the third equally.
The root stays periodic. Each residual is the largest absolute
departure from one period across the three corresponding output
rise intervals at half supply.

At TT the root period is 550 ps. Nominal data starts 130 ps after
each root and lasts 180 ps. With 1 fF of internal load, the original
drivers reduce 60 ps of input spread to 19.19 ps at the outputs.
The table compares the narrower drivers with assistance grounded at
the same 1 fF load. The last column uses 5 fF and full-size drivers.
Times are in ps.

| Corner | Period | Data delay / width | Input spread | Narrower drivers | Assist grounded | Full drivers, 5 fF |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| TT | 550 | 130 / 180 | 60 | 5.28 | 59.99 | 1.15 |
| FF | 360 | 80 / 120 | 40 | 3.65 | 40.03 | 1.00 |
| SS | 1600 | 390 / 500 | 180 | 20.31 | 179.73 | 6.16 |

These are interpolated half-supply crossings. The 5 fF residuals
are smaller than the maximum timestep. A TT repeat with that step
reduced from 4 to 2 ps gave 1.14 ps. In separate grounded 5 fF
controls, a relay pulse peaks at 1.610 V at TT and 1.187 V at SS.
Both miss the 90% requirement despite reaching half supply.

### Vary the thresholds

Each five-word run uses transistor ports and the same input order,
0, 15, 1, 5 and 3 packed as `B[1:0], A[1:0]`. It must store the
sums 0, 6, 1, 2 and 3. The signed shift applies to 180 NMOS devices
in the evaluation stacks. An equal and opposite shift in threshold
magnitude applies to the forward timing path. For GasP this covers
the NAND pull-down stack and sending PMOS in each of eleven stages,
33 devices. For the [clock-fed control](../pulses/chain.py) it covers
both transistors in 26 inverters, including the two extra inverter
pairs at the end. The netlists set and read back each instance's
`delvto` before the transient.

Use the `q_reads` field in [the archive](results.json) to distinguish
an incorrect value from a missed guard. It gives the word at the
designated read and the neighboring sampled interval over which every bit stays within
10% of its level. A null word means a stored voltage was ambiguous
at the read. These are deterministic shifts across each group of
devices. They give no probability of failure on silicon.

The following comparison uses 1 fF per internal rail, `matched` GasP
drivers and a 1.4 µm clock-fed inverter chain. Intersect the observed
all-bit Q plateaus across all five launches at 0, −25 and +25 mV.
Move both edges inward by 20 ps to preserve the read guard. The
remaining interval gives possible read offsets from each launch root.
This calculation addresses only the receiver voltages.

| Corner | Period (ps) | Read at 2P (ps) | Clocked offsets (ps) | GasP offsets (ps) | Nominal clocked / GasP energy (pJ) |
| --- | ---: | ---: | ---: | ---: | ---: |
| TT | 550 | 1100 | 1023.5–1396.0 | 1103.5–1464.0 | 48.04 / 43.85 |
| FF | 360 | 720 | 645.5–878.5 | 687.5–917.5 | 54.11 / 51.46 |
| SS | 1600 | 3200 | 3119–4231 | 3519–4511 | 35.90 / 34.47 |

At TT and 550 ps, the minimum advance of valid Q before the scheduled
read is 36.5 ps with GasP and 116.5 ps with the clock-fed control.
With −25 mV on data and +25 mV on timing the sampled margins fall
to 16.5 and 96.5 ps. GasP still gives the correct sum at each read.
A 1 ps repeat gives 1.613 V on `q1` at the 2130 ps guard boundary
for the second launch, below the 1.620 V requirement.

At SS the GasP circuit misses the read even without a threshold
shift. Four of the five words have an unsettled Q at 2P. The
clock-fed circuit returns the right sums at SS, but its first timing
tap has a runt at +25 mV on data and −25 mV on timing. All five
pulses peak at 1.235–1.245 V against a 1.260 V minimum. A repeat
with the maximum timestep reduced to 2 ps gives the same range.
The separate 5 fF GasP circuit at 1950 ps also misses its SS read
under the opposite shifts. Its guarded offsets span 4011–5226 ps,
later than the 3900 ps read.

Reading at **2.25P** instead places every matched GasP sum inside its
guarded interval. The check covers the same five words at all three
shifts and the full 16-word nominal traces. This offset was selected
after seeing the waveforms. No extra clock phase or sampling flop
is present in the circuit. A later observation cannot repair a runt
timing pulse.

The energy column integrates `-VDD × I(Vdd)` by the trapezoid rule
over the five-word nominal burst including reset and drain. The
endpoints are 0 to 6250.375 ps at TT, 0 to 5300.375 ps at FF and
0 to 11700.375 ps at SS. The measurements include timing and
arithmetic circuits, transmitters and receivers. The ideal clock,
clear and input sources supply their own drive energy outside
this integral.

### Delay the drain

Three TT decks change when the same gated drain becomes ready. They
launch five words 650 ps apart with 5 fF per internal rail. The waiting
time below starts when the next request reaches a link whose destination
is still full and ends when that destination falls through half supply.

| Ready at (ps) | Longest wait (ps) | Largest tap hop (ps) | Drain pulses |
| ---: | ---: | ---: | ---: |
| 100 | 0 | 85.81 | 5 |
| 2320 | 325.57 | 449.34 | 5 |
| 3950 | — | — | 2 |

In the second run the final timing stage waits for room, then
recovers. The last run loses pulses starting at link `fp8`. The
three stored bits still read back the right sum on every launch.
Checking each timing wire catches this failure even though the data
gates can evaluate without the pulse.

## Dot product

The [dot product record](dot4.json) covers four independent launches
through 452 dual-rail gates. A 16-tap GasP chain drives the transmitter
tree and each of the 15 logic levels. The [connected test](dot.py)
uses the same `v1` network, tree loads and vectors as the
[clock-fed dot product](../tile/README.md). At TT, 1.8 V and 25 °C,
the ten stored bits read back 0, 900, 333 and 155 two periods after
their respective 1 ns clock edges.

The next launch reached all 32 input pairs 82–103 ps before the first
previous result rail rose. At least 24 gates still carried the previous
wave during each launch. The earliest output led its local `fast`
pulse by 96.9 ps at half supply. Of the 40 result pulses,
[27 reached half supply](dot4_phase.json) before their own `fast` input
reached 10%. The [clock-fed control](../review/README.md) had 34 such
pulses. The read values alone cannot establish phase correction at
those gates.

## 2×2 tile

The [GasP tile](tile.json) and [clock-fed tile](../tile/v1b/tile.json)
use the same grouped `v1b` circuit, ideal input sources and receiver
latches. At TT, 1.80 V and 25 °C, each takes six launches 1 ns apart.
The sixth repeats the previous operands. Both circuits return all
six 40-bit results at the scheduled 2 ns read delay. At that spacing
the tile accepts a billion operand sets per second, or four billion
four-term dot products per second during the burst.

| Observation | Clock-fed | GasP |
| --- | ---: | ---: |
| Schematic transistors | 58,728 | 59,088 |
| Root to result rail midpoint (ps) | 1408–1500 | 1482–1604 |
| Minimum time Q is stable before read (ps) | 297.5 | 192.5 |
| Minimum time Q stays stable after read (ps) | 400 | 400 |
| Minimum input lead over first previous result (ps) | 140.7 | 163.7 |
| Supply energy from 0 to 7600 ps (pJ) | 2977.86 | 2917.18 |

The four GasP chains have 17 taps each. All 72 state wires
produce six complete pulses and return low. The receiving link
fills 21.1–25.5 ps before the sending link clears at half supply.
The earliest new request arrives 808 ps after its destination
clears. Tap spacing is 82.9–83.2 ps. The trees distribute the
last assist pulse to all 40 result gates 1581–1586 ps after the
launch edge.

At each new input arrival 100–116 gates still carry the old
wave, including 20–32 arithmetic gates. Of 240 result rises,
[149 precede the 10% crossing](tile_phase.json) on their local
assist and 226 precede its midpoint. The energy saving on this
burst is 2.04%, with 105 ps less settling time before the read.
The last observation ends at 7600 ps, limiting the measured hold
time to 400 ps. These six nominal launches establish overlap and
correct storage. The adder's threshold and phase tests do not
establish tile tolerance to local variation.

## Timing area

The [packing model](../area/README.md#check-the-estimate) gives an
isolated timing circuit cost including injector and drain or the
clocked shapers. Use its median folded-device estimate for both.
The adder includes a proxy for one unoccupied 5 fF load. The larger
circuits have separate trees of equal area in each comparison.

| Timing circuit | MOS devices, clocked / GasP | Area (µm²), clocked / GasP |
| --- | ---: | ---: |
| Adder, 11 taps, 1 fF, narrower drivers | 126 / 186 | 321.56 / 321.56 |
| Adder, 11 taps, 5 fF, full drivers | 126 / 186 | 321.56 / 371.61 |
| Dot product, 16 taps | 176 / 261 | 440.42 / 515.49 |
| Tile, four 17-tap chains | 744 / 1104 | 1861.79 / 2182.09 |

The [area records](../area/results.json) cover the original GasP
widths. [The adder check](test_gasp.py) separately expands the
narrower drivers. With transmitters and receivers the 1 fF adder
contains 1,334 devices compared with 1,274 in the clocked version.
The equal rounded timing area comes from narrower transistors and
site rounding. These are packing estimates before placement and
routing. The wire capacitances carry no cell area.

## Reproduce

Run the offline checks from `wave-physical` with the sibling `wave-array`
checkout available.

```sh
python3 -B -m unittest discover -s surfing/gasp
```

To repeat the transistor simulations, use ngspice with KLU support and
the [pinned public models](../README.md#reproduce). The adder and larger
kernels have separate commands.

```sh
python3 -B surfing/gasp/run.py
python3 -B surfing/gasp/dot.py dot4
python3 -B surfing/gasp/dot.py tile
```

Each command writes decks, ngspice logs, binary traces and results under
`build/surfing/gasp/`. The dot product and tile use subdirectories named
after the kernel. Pass `--saved` to recompute the measurements from
existing traces. The 53 adder cases include deliberate failures.
The sweep checks that each counterexample still fails for the
recorded reason. Use `python3 -B surfing/gasp/run.py --name tt_matched`
for a single case. Only the full adder sweep writes its `results.json`.

The simulations use estimated loads and ideal supply
rails. They do not include extracted transistor or interconnect parasitics.
