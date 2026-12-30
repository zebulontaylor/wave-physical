# Surfing arithmetic with a traveling timing pulse

Follow a carry through the [two-bit adder](arithmetic/README.md) or
open the [waveform viewer](../../wave-lab/traceview/surfing/README.md)
to see when each result arrives relative to its timing pulse.
In the ten-stage adder at TT, the launch phases of two `3 + 1` inputs differ by 60 ps.
The largest residual across the three result bits is 4.82 ps with
assistance and 59.99 ps with the timing inputs held low.

The [benchmark comparison](../../wave-lab/reports/surfing/README.md)
tracks what carries over to the four-product reduction and 2×2 tile.
Use that comparison for area, throughput and variation. The
[pulse checks](../../wave-lab/reports/surfing/check/README.md)
identify the arithmetic and timing evidence behind each measurement.
From `wave-lab`, run `make surfing` for the [demo](../../wave-lab/scripts/surf_demo.py).
It simulates the adder in ngspice and replays tile events using measured
cell delays.

| Question | Circuit or experiment |
| --- | --- |
| How does one clock produce the timing pulses? | The [timing chain](pulses/README.md) shapes each pulse with local gates. |
| How do bits enter, propagate and leave? | The [boundary circuits](io/README.md) convert held bits to pulses and back. [Dual-rail gates](cells/README.md) evaluate and reset. |
| Which gates implement the arithmetic? | The [logic graph](../../wave-array/surfing/README.md) defines the operand order and fanout at each level. |
| Which gates can drop FAST? | The [dual-rail search](compile_dot/fast/README.md) checks where static gates can replace timed gates on a four-product dot. |
| Can ordinary gates work between pulses? | The [single-rail mapper](single_rail/README.md) balances paths between banks of FAST relays and checks the routed evaluation windows. |
| Why can a carry arrive too early? | The [loaded majority comparison](cells/balanced/README.md) measures simultaneous discharges in schematic and extracted cells. |
| Does the adder work with cell capacitances? | The [extracted adder](cells/extracted/README.md) includes the transmitters, clock taps, arithmetic and output latches. |
| How does routing affect the pulses? | The [cell layouts](layout/README.md) define pin positions and internal capacitances. The [routed-wire test](extracted/README.md) checks pulse loss on long paths. |
| How does a threshold change affect a carry? | The [adder stress tests](stress/README.md) shift selected devices and check whether the pulse survives. |
| Does a chosen clock still work with local device variation? | [Replay a compiled route](compile_ocv/README.md) with device mismatch and opposing threshold shifts on the data and clock paths. |
| How well do isolated gate measurements predict a connected circuit? | The [delay comparison](fitted/README.md) tests the effect of loading and pulse shape. |

## Control experiment with an isolated AND gate

The following experiment uses prescribed timing pulses. Its FF and SS
rows change process at fixed supply and temperature. The connected
arithmetic experiments above vary all three.

A traveling timing pulse can reduce the distance between early and late
data arrivals. In a six-gate ngspice chain at slow process, a 71.15 ps
input spread fell to 19.60 ps. Delaying the timing pulse another 10.67 ps
per gate reduced that spread to 2.98 ps at the same launch rate.

The [circuit](and.spice) implements the topology in
[Winters and Greenstreet, Fig. 8](https://www.cs.ubc.ca/~mrg/mypapers/micro03.pdf#page=8)
with new sizing and public SKY130 transistor models. Ideal sources supply
the timing pulses. The [fixed-delay 2×2 tile](../../wave-lab/reports/arithmetic/README.md#four-dot-products-on-a-shared-input-bank)
uses static cells. The [surfing tile](tile/README.md) has its own
pulsed datapath, timing chain and storage at its boundaries.

### Measure the gate

Two series NMOS devices discharge node `g` when both inputs rise.
An inverter drives `y`, and three inverters feed back a delayed reset.
When `fast` rises, the keeper turns off and a weak NMOS raises `y`
partway toward a logic high. This shortens the delay of an incoming event.

For each [saved curve](results.json), the two inputs rise together.
Phase is data arrival minus `fast` arrival, measured at half supply.
The sweep moves phase from −250 to +600 ps in 10 ps steps. A negative
phase means data arrives first. Data and `fast` pulses are 150 and 250 ps
wide at half supply with 30 ps linear edges. The output drives 6 fF.
At 1.8 V and 25 °C only the process models change across rows.

| Process | Delay with `fast` low (ps) | Minimum sampled delay (ps) | Minimum with −25 / +25 mV shift (ps) | Nominal timing step (ps) |
| --- | ---: | ---: | ---: | ---: |
| TT | 64.760 | 44.759 | 43.946 / 45.606 | 53.839 |
| FF | 51.601 | 35.453 | 34.815 / 36.115 | 42.772 |
| SS | 85.851 | 58.972 | 57.963 / 60.049 | 71.153 |

The threshold shift changes BSIM4 `delvto` on both evaluation devices together.
All other devices retain their corner values. This deterministic local
perturbation has no assigned probability. At each corner a step between
the assisted and unassisted delays lets early events fall back toward
the leading edge and late events advance toward it. No single step fits all
corners because the SS minimum already exceeds the FF unassisted delay.

The simulation applies data every 2 ns. The first pulse conditions the
floating stack midpoint. Two `fast`-disabled controls bracket the sweep.
The delay checks reject missing or extra half-supply crossings, pulses
that fail to reach 90% of supply and controls that differ by more than
0.1 ps.
`recovery_ps` bounds the sampled time from input rise until `y` stays
below 10% and `g` and the reset gate stay above 90% for the rest of
the slot. It includes late timing pulses. It does not establish the
minimum repeat interval.

### Connect six stages

Use the [phase model's](../../wave-eda/variation/SURFING.md) nominal step
`F`, the geometric mean of the first two delay columns. The timing
sources repeat every `24 F`. The first launch uses the interpolated
phase where the descending delay curve crosses `F`. The next two launches
move half a step earlier and later. Each gate drives both inputs of the
next gate and 1 fF of extra capacitance. The last gate drives 6 fF.
The table compares the two launch phases at the input and after six
gates, all in ps.

| Process | Input spread | Output spread with `fast` low | Output spread with `fast` pulsed | Output widths with `fast` pulsed |
| --- | ---: | ---: | ---: | ---: |
| TT | 53.84 | 53.86 | 6.04 | 150.05 / 151.00 |
| FF | 42.77 | 42.81 | 2.23 | 109.10 / 117.36 |
| SS | 71.15 | 71.15 | 19.60 | 222.19 / 220.43 |

At SS, reusing the isolated curve six times predicts only 1.23 ps of
spread. Connected gates change slew, loading and pulse width. The late
event drifts later relative to `fast` from stage two onward. Sweeping
only the timing step at 100, 105, 110, 115 and 120% of `F` gives output
spreads of 19.60, 11.61, 5.84, 2.98 and 1.77 ps. The last setting
takes 85.38 ps per step, longer than the 84.42 ps unassisted delay with
the −25 mV shift. Choosing the narrowest pair would lose that margin.

The two-phase comparison tests neither a complete capture interval nor
long-term stability. The circuit omits the paper's self-timed GasP path,
independent fan-in timing and extracted parasitics. Device geometry
assumes 0.15 µm channels and isolated 0.29 µm source and drain
extensions. In the SS sweep, voltage excursions took
`g` down to −0.31 V and `y` up to 1.91 V. Check these excursions with
extracted junctions and supply impedance before relying on the circuit.

### Stress an inactive input

Hold both inputs of the first gate low. Its output drives 3 fF and
one input of a second AND. Pulse the second gate's `fast` 60 ps after
the first, then its other input 20 ps later. Add a 150 ps voltage pulse
in series with the inactive rail at that same instant, stepping from
0 to 1000 mV by 100 mV. A false event is a second-gate output reaching
0.9 V. This measures sensitivity to one injected waveform.

At FF, the first false event occurs at 800 mV of injected noise with
the first gate's `fast` disabled. Enabling its nominal 0.8 µm assist
device raises the inactive output to 0.229 V without injection and
reduces the first failing amplitude to 600 mV. Increasing that device
to 3.2 µm raises the peak to 0.660 V and reduces the first failing
amplitude to 100 mV. The [results](results.json) include the full grid.

## Reproduce

The transistor experiments share the model cache under
`build/surfing/models/`. Follow the instructions for the circuit you
want to simulate. The isolated gate below is a small test of the model
and simulator setup.

### Reproduce the isolated gate and six-stage control

Run from `wave-physical` with Python 3.10+. The offline check verifies
the saved measurements and source hashes.

```sh
python3 -B -m unittest discover -s surfing
```

To repeat the transients, install ngspice (the saved run used 45.2).
The [sweep](sweep.py) downloads about 6 MB on first run. It checks
[SHA-256 hashes](models.sha256) for the 1.8 V NMOS and PMOS model
files and layout-dependent parameters from
[SkyWater's SKY130 primitives](https://github.com/google/skywater-pdk-libs-sky130_fd_pr/tree/f62031a1be9aefe902d6d54cddd6f59b57627436).
It uses the scale and zero `dlc_rotweak` settings from
[the model setup](https://github.com/google/skywater-pdk-libs-sky130_fd_pr/blob/f62031a1be9aefe902d6d54cddd6f59b57627436/models/all.spice).

```sh
python3 -B surfing/sweep.py
cmp surfing/results.json build/surfing/results.json
```

Inspect `build/surfing/*.sp`, `*.log` and `*.dat` for the decks,
diagnostics and transient vectors. The maximum timestep is 2 ps with
linear interpolation at crossings. Halving the timestep changed the SS
output spread at the nominal timing step from 19.598 to 19.579 ps.
The JSON includes the simulator version and source hashes, so a different
build can change the file even if measured timings agree.
