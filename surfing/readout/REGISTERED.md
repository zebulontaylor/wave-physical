# Check the registered signal routes

The [2×2 tile](registered-tile.json) returned all **240 expected bits**
at a **624 ps launch period** with its extracted signal wires. All 40
outputs were stable together from 2613.5 to 2886.5 ps after each
launch. The fixed read at 2656 ps recovers each word. The smallest
setup or hold margin is 8.241 ps on the low bit of the fourth sum.
These results use six words at 1.8 V and 25 °C with a 5 ps maximum
step. The [nine-word stress test](#check-the-reset-failure-at-624-ps)
fails the internal rail reset guard on the same circuit and schedule.
The ideal clock source provides the waveform at the block port.
See the [driver tests](../root_drive/README.md) for upstream drive.

## Compare the two tile periods

Both cases use the same [route](../registered_route/tile_reg.json).
Six launches include five distinct words and one immediate repeat.
Three more clocks hold the final operand to retire the results.
The 624 ps case launches 1.603 billion tiles per second during the burst.
That rate excludes startup and drain.

| Measured quantity | [640 ps](registered-tile-640.json) | [624 ps](registered-tile.json) |
| --- | ---: | ---: |
| Clock high / low (ps) | 303 / 337 | 303 / 321 |
| Input change center vs rising edge (ps) | −143 | −135 |
| Applied 10/90% input interval (ps) | −111 to 465 | −103 to 457 |
| Sampled input interval (ps) | −110.5 to 464.5 | −102.5 to 456.5 |
| Latch setup / hold margin (ps) | 28.954 / 358.268 | 20.943 / 350.268 |
| Data lead / trail margin at transmitter (ps) | 19.136 / 15.499 | 8.654 / 10.365 |
| Capture setup / hold margin (ps) | 124.964 / **−19.632** | 76.463 / **8.241** |
| Capture clock high / low margin (ps) | 102.712 / 70.501 | 102.449 / 54.200 |
| Common 40-bit interval from launch (ps) | 2662.5 to 2950.5 | 2613.5 to 2886.5 |
| Fixed registered read from launch (ps) | 2720 | 2656 |
| Correct bits | 240/240 | 240/240 |
| Quiet tail (ps) | 529.5 | 469.5 |
| VDD energy over all nine clocks and drain (pJ) | 2550.973 | 2534.313 |

At 640 ps the low bit of every sum misses hold. In the
[640 ps pin record](registered-tile-640-pins.json), bit 30 stays
inside its 10/90% band for 18.368 ps after the sixth capture edge.
The requirement is 38 ps. A half-supply crossing check alone would
report 2.909 ps of positive margin. The measured outputs are correct
but the run fails the timing guard.

The edge that captures word `n` follows root edge `n+3`. The next data
change starts with word `n+1`. Reducing the period by 16 ps moves the
capture two intervals, or roughly 32 ps, earlier relative to the next
data. The shorter spacing also leaves less time to change the input
before the next transmitter pulse. Moving the external data 8 ps
later balances the transmitter lead and trail. In the
[624 ps pin record](registered-tile-pins.json), bit 30 holds for
46.241 ps. Bits 0–6 of each sum sample 223.165–232.116 ps after
edge `n+3`. Bits 7–9 sample 404.777–414.810 ps after that edge.
Read all ports at `n+4` plus 160 ps.

## Check the reset failure at 624 ps

The [nine transfer inputs](../../../wave-eda/surfing/transfer/routed/guide640_extremes_plan.json)
reveal an internal failure that the six-word run misses. The
[stress run](registered-tile-stress.json) holds the ninth operand for
three more clocks. All 360 registered bits are correct at 2636, 2656
and 2676 ps after their respective launches. The
[capture pins](registered-tile-stress-pins.json) give 70.227 ps of
setup margin and 3.221 ps of hold margin. The common output interval
remains 2613.5–2886.5 ps. This burst **fails** because four driver pairs
and eight receiving pairs miss the joint reset limit.

Both rails must fall below 0.180 V at the same sample between consecutive
pulses. After zero-based launch 6, the lowest joint sample on pair 379
occurs at 5354.5 ps. Rail `n379` still measures 0.413808 V. Its sinks
`xg409:cf` and `xg410:cf` measure 0.414379 and 0.414188 V. Pair 331,
which motivated the test, stays within the reset limit on this route.

| Driver pair | Largest reset trough (V) | Missed gaps after launches |
| --- | ---: | --- |
| 331 | 0.044355 | None |
| 348 | 0.261033 | 6–10 |
| 379 | 0.413808 | 5–10 |
| 621 | 0.290461 | 5–10 |
| 628 | 0.180582 | 7 |

The [guard record](registered-tile-stress-guards.json) includes both
rail voltages and the sample time for all eleven gaps on each affected
pair. Including repeated drain words, 18 driver gaps and 36 sink gaps
miss reset. The [replay](stress.py) checks pulse ordering, the number of
failed pairs, the worst troughs and all three output reads against the
archived waveform digest.

## What the tile includes

The [tile interface](reg_tile.py) has 64 low-transparent latches with
an inverter before each latch and one output driver per operand bit.
Each driver serves two transmitters. The latch clocks close
121.369–125.232 ps after the rising root edge at 624 ps. The 128
transmitters see 328 actual data transitions with at most 7.277 ps
between the two copies. The [launch probe](probe-tile.json) uses the
first timing stages and the two transmitters on each wire to check
the input phase separately.

The 1,984-cell design includes 52,830.6688 µm² for the arithmetic,
pulse circuits and pad footprints plus 5,014.8096 µm² for 64 latches,
40 output flops, 64 data drivers, 128 inverters and 28 clock buffers.
The occupied area is **57,845.4784 µm²**. The legal rows span
113,666.5152 µm². Both periods use all 9,840 cell signal pins and
106 block ports, 9,293 wire resistors, 12,185 ground capacitors and
27,128 coupling capacitors. Clock, data, clear and output wires use
the extracted network. Each output sees another 6 fF at its port.

The ideal root drives 162.297 fF of wire plus 24 `clkbuf_4` inputs,
or approximately 212.841 fF including TT pin capacitance. At 624 ps,
the 80 ps linear ramps give 47.773–50.847 ps slew at the first buffer
inputs. Their 50% arrival times range from 0.268 to 17.102 ps after
the root. The four timing spines see the same clock after
197.372–203.452 ps. All 11,016 driver pulses and 19,224 logic-input
pairs arrive in order. Even the latest next transmitter and first-level
product pulses rise at least 130.943 and 21.090 ps before the previous
word reaches its first receiver. The lowest data peak was 1.75801 V
and the highest joint reset trough was 0.14505 V. The weakest timing
pulse reached 1.64890 V, 28.90 mV above the required 90% of supply.

A [separate fanout fixture](split.json) drives two pairs of clock
inverters and four inactive output flops from one `clkbuf_4`. With
5.19–7.11 fF of lumped wire load, its first-to-last clock delay is
209.483–214.269 ps. Giving each pair its own buffer and 0.5–1 fF of
wire reduces that delay to 172.025–173.430 ps in the fixture. The
optional `reg_tile.interface(split=True)` adds four buffers, or
30.0288 µm². This estimate excludes the extra upstream clock load
and coupling. Both measured routes above use the original fanout.

The [corner fixture](split-pvt.json) adds one `clkinv_2` to the end
of each split branch and leaves the new inverter output unused. At FF
the shortest unmodified 20–80% slew was 9.807 ps. That falls outside
the Liberty table, which starts at 10 ps. The following measurements
span 0.5–2 fF between the first buffer and the inverter pair, with
two DFFs on the final leaf. The [width check](../registered_pvt/limits.py)
uses the worst observed slew for both edges.

| Corner | Source period / high (ps) | Loaded leaf slew (ps) | Minimum high / low (ps) | Required high / low (ps) |
| --- | ---: | ---: | ---: | ---: |
| FF, 1.95 V, −40 °C | 420 / 200 | 14.433–15.103 | 213.486 / 206.318 | 115 / 139 |
| TT, 1.80 V, 25 °C | 640 / 303 | 21.203–21.924 | 317.747 / 321.866 | 216 / 254 |
| SS, 1.40 V, −40 °C | 3290 / 1560 | 45.164–76.769 | 1710.659 / 1568.299 | 947 / 1236 |

The optional `spares=True` places this load on all 24 capture branches
and adds 120.1152 µm². These are clock-only measurements with the data
pins held low. They leave full arithmetic timing and single-sink leaf
behavior to a test of the complete circuit.

## Compare the standalone dot

The [routed dot](registered-dot.json) returned all **60 expected bits**
at a 640 ps launch period. The ten output ports held each word together
from 2642.5 to 2935.5 ps after launch. The fixed read at 2720 ps falls
inside that interval for all six words. The smallest guarded margin was
6.626 ps of hold at the least significant output flop.

This is a nominal TT transient at 1.8 V and 25 °C, with a 5 ps maximum
step. Six launches include five distinct words and one immediate repeat.
Three additional clocks hold the final operand and retire the results.
The 1.5625 billion launches/s exclude startup and drain. The dot computes
one of the four sums in a 2×2 tile.

## From the block ports to the output flops

The [bench](registered.py) uses the
[registered placement and interconnect](../registered_route/README.md).
It maps each signal terminal in the SPICE models to a distinct SPEF
endpoint. The dot has 2,576 cell endpoints, 44 ports, 2,419 resistors,
3,185 grounded capacitors and 6,656 coupled capacitors. This includes
the clock, data and clear wires, the launch and capture banks and
their connections to the arithmetic. The generated cells use their
[transistor models](../autocell/README.md). The latches, flops and
buffers use the SKY130 HD transistor models. Each DFF drives its
extracted output wire and a 6 fF load at the port. The
[lumped boundary experiment](ROUTED.md) uses different loads.

| Dot area | µm² |
| --- | ---: |
| Arithmetic, transmitters, receivers, timing cells and pad footprints | 13,207.6672 |
| 32 `dlxtn_1` latches, 10 `dfxtp_1` flops and 89 buffers and inverters | 2,009.4272 |
| Total cell area | 15,217.0944 |
| Legal row area | 28,242.0864 |

The applied clock has 303 ps high and 337 ps low at half supply.
Its 80 ps linear ramps give 48 ps slew between 20% and 80%.
The ideal source drives 64.7413 fF of wire plus eight `clkbuf_4`
inputs, estimated at 2.106 fF each from the TT Liberty file. The
81.5893 fF estimate counts coupling once. ngspice connects both
terminals of each coupling capacitor and uses transistor loads.
The waveform at all eight first buffers has 47.807–48.218 ps slew
and 0.463–2.424 ps delay at half supply.

The test assumes the clock and data waveforms at the block ports.
The upstream generator, data drivers, package and supply drop remain
outside this area and timing result. The supply delivers 645.075 pJ
across startup, the nine clocks and drain. This excludes energy
supplied by ideal input sources. The pulse and setup margins cover
the measured transitions at this corner. They do not bound process
variation, jitter or operation with other traffic.

## Choose the input phase

Applying the [earlier data phase](registered-dot-early.json) from
the lumped boundary test produced all 60 correct bits but left only
8.008 ps after a launch pulse. The transmitter requires 26 ps.
Moving the center of the 80 ps input transitions from −174 to −135 ps
relative to the rising clock met the guard with the same route.
The supplied 10/90% data interval extends from −103 to +473 ps.
The samples show every word stable from −102.5 to +472.5 ps. This
describes the tested stimulus. No phase sweep establishes a maximum
allowed skew.

| Dot timing | Measured worst case (ps) | Required (ps) | Margin (ps) |
| --- | ---: | ---: | ---: |
| Latch setup | 216.478 | 193 | 23.478 |
| Latch hold | 356.731 | 26 | 330.731 |
| Data lead at transmitter | 41.252 | 20 | 21.252 |
| Data trail at transmitter | 48.718 | 26 | 22.718 |
| Flop setup | 285.424 | 172 | 113.424 |
| Flop hold | 44.626 | 38 | 6.626 |
| Flop clock high | 310.309 | 209 | 101.309 |
| Flop clock low | 319.058 | 247 | 72.058 |

The latches close 113.978–115.769 ps after the root edge. The [input
check](registered.py) uses the sampled 10/90% bands at every local
latch D pin and at both ends of the 10% transmitter pulse. It also
checks every interpolated transition using the
[200 ps search offset](ROUTED.md#connect-the-boundary).
Across the nine launches, all 2,754 driver pulses and 4,806 gate-input
pulse pairs arrived in order. The last new transmitter and first-level
gate pulses rose at least 110.687 and 22.805 ps before the prior
word's first receiver pulse. The last 534.5 ps were quiet.

The [pin record](registered-dot-pins.json) shows each rising capture
clock, corresponding D and Q intervals, and receiver rails. The SR
latches see 327.262–513.624 ps pulses at half supply. Clear falls at
115 ps and the first rising clock occurs at 200 ps. Three fill clocks
initialize the unreset DFFs before a result becomes valid. Bits 0–6
use local clock edges 206.237–212.988 ps after root edge `n+3`.
Bits 7–9 sample 386.130–387.935 ps after the same edge. The checker
reads every output port at `n+4` plus 160 ps.

For the [Liberty constraints](registered-limits.json),
[liberty.py](liberty.py) bounds the delay tables over the first
rectangle starting at 10 ps slew. It rounds the largest observed
20–80% slew up to the next 5 ps grid point for interpolation. The
resulting 65 ps D and 20 ps clock ceilings describe the calculation.
Headroom to these ceilings is a rounding residual. Setup and hold use
the [same guards](README.md#timing-checks) as the other capture
checks. The stored pin events replay the output decisions. Rechecking
the input and internal arithmetic waveforms requires the full transient.

## Reproduce

Run from `wave-physical`. The offline tests replay the pin events
against the archived route, expected dot products and timing limits.

```sh
python3 -B -m unittest surfing.readout.test_registered
python3 -B surfing/readout/verify.py
```

For live transients, [route the registered cases](../registered_route/README.md)
and use the [ngspice models](../README.md#reproduce). Choose a new
work directory for each simulation. To regenerate the Liberty
constraints, set [`SKY130HD`](../../README.md#map-and-time-the-designs)
and compare the final command's output to `registered-limits.json`.

```sh
suite=surfing/readout
route=build/surfing/registered_route/dot4_reg
work=$(mktemp -d)
nice -n 8 python3 -B "$suite/probe.py" "$route" "$work/probe" --phase=-135 --simulate
nice -n 8 python3 -B "$suite/registered.py" "$route" "$work/dot" --phase=-135 --simulate
tile=build/surfing/registered_route/tile_reg
nice -n 8 python3 -B "$suite/probe.py" "$tile" "$work/launch" --phase=-150 --simulate
nice -n 8 python3 -B "$suite/registered.py" "$tile" "$work/tile" --period 624 --phase=-135 --simulate
nice -n 8 python3 -B "$suite/registered.py" "$tile" "$work/stress" --period 624 --phase=-135 --stress --simulate || test "$?" = 1
python3 -B "$suite/stress.py" "$work/stress" | cmp "$suite/registered-tile-stress-guards.json" -
for corner in tt ff ss; do
    nice -n 8 python3 -B "$suite/split.py" "$work/split-$corner" --corner "$corner" --simulate
    nice -n 8 python3 -B "$suite/split.py" "$work/load-$corner" --corner "$corner" --loaded --simulate
done
python3 -B "$suite/liberty.py"
```

Omit `--simulate` to remeasure an existing `trace.raw`. The
probe and registered runs save `results.json` and return 1 on a failed
guard. The split fixture prints its measurements. To see the
early-phase failure, run the dot command with a fresh directory and
`--phase=-174`. For the tile hold failure, rerun the tile command with
`--period 640 --phase=-143`.

The stress command expects status 1 for the four driver and eight
sink failures above. The next command compares the regenerated gap
and read measurements with the archived values.

The [three-clock probe](probe.py) screens input phase with zero, all
ones and zero. It retains the input circuits, initial timing stages,
transmitters and clock input buffers. Coupling to omitted logic sees
ground and the missing logic contributes no gate capacitance. The
[dot probe](probe-dot.json) gave 22.424 and 24.150 ps of lead and
trail margin. Only the full transient includes the full set of
switching neighbors and validates arithmetic and registered outputs.
