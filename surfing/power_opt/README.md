# Find where supply energy goes and choose a clock pulse

The [registered tile comparison](../matched_power/) measures energy at the
supply. To identify expensive circuits, we split the same supply by function
on a [routed registered dot](../readout/registered-dot.json) at TT, 1.8 V,
25 °C and a 640 ps period. The dot and tile use the same Tight arithmetic
library. Separately, [clock.py](clock.py) tests shorter pulses in generated
designs, rejects electrical failures and checks new words at a frozen read.
For intermittent requests, [the idle-slot experiment](IDLE.md) gates
the timing spine while older waves continue to the receivers.

## Supply breakdown

On the dot, the assist devices draw **32.9%** of the occupied-cycle
energy. Pulse distribution draws **21.0%**, mostly in the last drivers.
The [30 measured currents](budget.json) group instances by their supply
terminals. Each row includes the load driven by those devices, including
wire, receiver capacitance and any short-circuit current.

| Supply group | Instances | pJ per result in burst | pJ per occupied cycle | fJ per instance per occupied cycle |
| --- | ---: | ---: | ---: | ---: |
| Timing spine and end loads | 32 | 1.956 | 1.305 | 40.8 |
| Pulse shaper | 12 | 2.534 | 1.692 | 141.0 |
| Branch inverter | 16 | 4.873 | 3.254 | 203.4 |
| Leaf inverter | 43 | 13.273 | 8.852 | 205.8 |
| Dual transmitter | 32 | 6.937 | 4.637 | 144.9 |
| AND | 70 | 20.514 | 13.582 | 194.0 |
| Relay | 58 | 15.635 | 10.366 | 178.7 |
| Majority | 54 | 16.446 | 10.982 | 203.4 |
| XOR | 6 | 1.680 | 1.123 | 187.2 |
| Three-input XOR | 54 | 16.457 | 11.024 | 204.1 |
| Receiver | 10 | 0.645 | 0.577 | 57.7 |
| Launch latches and data drivers | 96 | 3.599 | 2.533 | 26.4 |
| Output flops | 10 | 0.547 | 0.439 | 43.9 |
| HD clock buffers and inverters | 25 | 2.405 | 1.601 | 64.0 |
| **Total** | | **107.502** | **71.965** | |

The five dynamic cell families above cost 47.076 pJ per occupied cycle.
Their source and drain currents split as follows.

| Cell | Assist NMOS (pJ) | Precharge PMOS (pJ) | Output PMOS (pJ) |
| --- | ---: | ---: | ---: |
| AND | 7.130 | 2.283 | 4.180 |
| Relay | 5.642 | 2.447 | 2.277 |
| Majority | 5.162 | 2.901 | 2.922 |
| XOR | 0.597 | 0.270 | 0.257 |
| Three-input XOR | 5.117 | 2.548 | 2.947 |

Keepers add 0.411 pJ and signed bulk and capacitor currents return
0.013 pJ over this window. The assist devices both charge outputs and
conduct against the pull-downs. Removing them changes the other currents
and timing. The split alone cannot measure the savings from removal.

### Relate the dot to the tile

The [tile](../matched_power/) uses a different clock period, shares
launch logic and has longer wires. Its 624 ps setting failed reset on
a later stress run. Treat this table as a diagnostic projection only.
Each entry multiplies the measured tile-to-pipeline energy ratio by
the corresponding dot fraction in the same window.

| Share of pipeline energy | Burst per result | Occupied cycles | Changing input |
| --- | ---: | ---: | ---: |
| Assist | 5.13× | 3.87× | 3.09× |
| Precharge | 2.25× | 1.71× | 1.39× |
| Output drivers | 2.73× | 2.06× | 1.64× |
| Keeper, bulk, local capacitors | 0.06× | 0.07× | 0.05× |
| Pulse distribution | 3.26× | 2.47× | 1.98× |
| Transmitters and receivers | 1.09× | 0.85× | 0.70× |
| Launch, capture and HD clock | 0.94× | 0.75× | 0.72× |
| **Measured total** | **15.46×** | **11.79×** | **9.57×** |

As a sensitivity check, setting the assist and pulse distribution terms
to zero and leaving all other terms fixed still gives 7.07×, 5.44× and
4.50×. In the occupied window that leaves 130.31 pJ per tile, above a
4× budget of 95.79 pJ. This arithmetic omits the energy of any replacement
timing circuit. Reducing cell counts, including relays, cuts several terms
at once.

For an estimate of wire switching, [budget.py](budget.py) counts the
0.9 V rising crossings at each internally driven extracted net, then
multiplies by capacitance and 1.8 V squared. The 3,204 tile nets give
20.50 pJ per occupied cycle from ground capacitance alone and 39.90 pJ
including coupling if neighbors hold steady. The 851 dot nets give
4.91 and 9.80 pJ. These estimates assume full swings and ignore transition
alignment and RC delay. They are already part of the measured supply draw.
Do not add them to the tables.

### Probe checks

[The probe deck](sense.py) gives each group its own ideal 1.8 V source.
The dynamic cells keep bulk and capacitor terminals on their original pin.
[The trace reader](parts.py) verifies that the former common source has
zero load, then adds the signed currents at every sample. The normal
[registered checker](../readout/registered.py) passes on the result.
Four uninitialized output bits resolve to different DC voltages.
The full nine-clock integral changes from 645.075224 to 645.011097 pJ
(−0.010%). From the second rising clock onward, all 26,350 saved signal
crossings agree within 0.065 ps. The largest supply-current difference
over the occupied cycles is 1.681 µA. Occupied energy changes from
71.965292 to 71.965204 pJ per cycle.

## Shorten the root pulse

[The clock sweep](clock.py) tests a set of high times with the normal
[compiler checks](../compile/). It chooses the lowest burst energy among
passing training points. Then it checks the chosen and default widths on
disjoint inputs, retaining the same period, input phase and read. Each
case below uses two six-word bursts at TT720 with nominal 30 ps ramps
and 6 fF on each output. The clock and data sources are ideal.

| Held-out adder | High (ps) | pJ/result | Occupied pJ/cycle | Occupied mW | Burst mW | Peak mW |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Routed Folded](route.json) | 360 | 38.941 | 38.951 | 54.10 | 31.57 | 62.09 |
| Routed Folded | 265 | 35.481 | 35.482 | 49.28 | 28.77 | 61.23 |
| [Optimized graph, Weak](weak.json) | 360 | 16.847 | 16.880 | 23.44 | 13.66 | 28.30 |
| Optimized graph, Weak | 170 | 16.236 | 16.274 | 22.60 | 13.16 | 28.53 |

Occupied cycles run from edge 3 to edge 6. Burst power includes the
tail through 7,400 ps. Peak power uses the largest sampled draw, with
at most 5 ps between samples. A lower mean can coexist with a higher peak.

* The routed adder uses the [same coupled wiring](../compile/evidence/routed/add8_wave_tt_holdout.json)
  for every trial. At 210 and 250 ps high the training Q words were
  correct, but 64 and 8 timing groups failed respectively. The weakest
  pulses peaked at 1.47459 and 1.61742 V, below 1.62 V. At 265 ps the
  minimum was 1.65000 V in training and 1.66150 V on new words. The
  1,653.75 ps read kept 246.25 and 193.75 ps of held-out Q margin.
  The shorter pulse saved **8.9%** of burst energy.
* The [optimized adder](../compile_energy/evidence/weak_add_test.json)
  uses the Weak cells with estimated wires. Training tested 170, 210 and
  360 ps. The selected pulse saved **3.6%** and kept 229.5 and 215.5 ps
  of held-out margin at 1,577 ps. Its graph, library and interconnect
  differ from the routed adder. Compare pulse widths within each pair.
* Shortening the [load-selected dot](../boost_power/evidence/drive_challenge.json)
  from 340 to [282 ps](drive282.json) at a 680 ps period failed on the
  eight development words. Eight timing pulses fell short, including
  1.59386 V on `f153`, and the 2,000 ps read was wrong. Keep the original
  width for this case. It uses replacement cells on inherited Folded wires.

The adder report's `quality` arrays contain observed and expected rising
edge counts, minimum peak V and worst reset V. The checks retain all
timing, arithmetic, receiver, input and output vetoes, including a 20 ps
read guard. These are finite TT electrical tests of held-input circuits.
They cannot qualify registered CPU operation or compensate for a failed
tile setting.

## Reproduce

Run from `wave-physical`. The offline tests check the archived partitions,
training selection and pulse quality, then reintegrate the signed held-out
currents in the [same format as the tiles](../matched_power/#reproduce).

```sh
python3 -B -m unittest discover -s surfing/power_opt
python3 -B -m surfing.power_opt.dot
```

To rerun the pulse sweeps, prepare the [compiler graphs and route](../compile/)
and [optimized graph](../compile_energy/). Keep the reference files and
use a new scratch directory. Add `--reuse` to recheck existing transients.

```sh
base=../wave-eda/build/surf_lower
work=$(mktemp -d)
nice -n 15 python3 -B -m surfing.power_opt.clock "$base/add8_wave.json" \
  "$base/add8_wave.hex" "$base/add8_wave_holdout.hex" --high 210 250 265 \
  --read 1653.75 --route build/surfing/compile_route/add8_wave --out "$work"
nice -n 15 python3 -B -m surfing.power_opt.clock "$base/opt/add8_wave.json" \
  "$base/add8_wave.hex" "$base/add8_wave_holdout.hex" --high 170 210 \
  --read 1577 --lef surfing/boost_power/weak.lef --out "$work"
nice -n 15 python3 -B -m surfing.power_opt.dot --out "$work/drive"
```

For the supply split, use the two original [registered routes](../readout/REGISTERED.md)
and ngspice 45.2 with KLU. The current probes require the original
six-word deck and sample hashes. A simulator build that changes the
samples cannot reproduce this comparison exactly.

```sh
route=build/surfing/registered_route
nice -n 15 python3 -B surfing/readout/registered.py "$route/dot4_reg" \
  "$work/dot" --period 640 --high 303 --phase=-135 --simulate
nice -n 15 python3 -B surfing/readout/registered.py "$route/tile_reg" \
  "$work/tile" --period 624 --high 303 --phase=-135 --simulate
nice -n 15 python3 -B -m surfing.power_opt.sense "$work/split" --src "$work/dot" --simulate
python3 -B -m surfing.power_opt.budget "$work/split" "$work/tile" --src "$work/dot"
```
