# Suppress idle launches

[Gate the timing spine](idle.py) only when a request is absent. The
external clock continues. A valid request always sends a pulse, even if
it repeats the preceding operands. A missing pulse leaves earlier waves
free to finish. Keep the validity pipeline on the external clock so that
the receiver's stored result is ignored on an invalid return.

The [TT720 adder measurements](idle.json) show **74.4% less energy per
useful result** with one request every four clock slots. With a request
every clock, gating added **0.64%**. The sparse case also has a higher
peak draw. Use the gate for intermittent work where enable arrives
early enough.

| Useful requests / slots | Gate | VDD pJ | pJ per useful result | Burst mean mW | Sampled peak mW |
| --- | --- | ---: | ---: | ---: | ---: |
| 4 / 16 | Off | 270.325 | 67.581 | 18.515 | 31.593 |
| 4 / 16 | On | 69.154 | 17.289 | 4.737 | 32.941 |
| 6 / 6 | Off | 100.669 | 16.778 | 13.604 | 27.529 |
| 6 / 6 | On | 101.312 | 16.885 | 13.691 | 29.376 |

These are pre-route measurements on a [compiled eight-bit adder](../compile_energy/evidence/weak_add_train.json)
with estimated wires and Weak logic cells. Each pair uses identical
operands, zero on every idle slot, 30 ps ramps, a 360 ps clock high and
6 fF per stored bit. With gating off the transmitter sends a valid dual-rail
zero word on each idle clock. The energy integral includes fill, drain and
the final settling interval through 14.6 ns for the sparse pair and 7.4 ns
for the continuous pair. Both use 1.8 V, 25 °C and at most 5 ps per sample.
The first root edge is at 200 ps. Reads occur 1,577 ps after each valid
external edge, with a 20 ps guard on each side.

The experiment tests a launch policy for the [timed CPU](../../../wave-rv32/surfing/exec/)
using a synthetic schedule. Validity tracking, issue logic, reset control
and the processor's clock tree lie outside this circuit. Estimating savings
for the 32-bit processor requires a separate measurement. A comparison
against a registered core would need the same valid and idle schedule
and comparable clock gating.

## Gate cost and timing

A low-transparent `dlxtn_1` latch holds the request bit through the high
phase. A `nand2_1` and `clkinv_2` drive the input of the original spine.
Each of the three added nets has a 1 fF wire estimate. These cells use
the [HD schematic models](../reference/README.md#model-the-cells-and-wires).
A series zero-volt probe attributes 0.689 pJ to the gate over the entire
16-slot burst and 0.454 pJ over the six dense slots. Both figures are
included in VDD. Insertion also changes pulse shape and the energy of
downstream cells.

The ideal clock input delivers a net 0.0233 pJ without gating and 0.0169 pJ
with gating over the 16 slots. The enable source delivers 0.0004 pJ.
On the dense burst the clock figures are 0.0087 and 0.0114 pJ, and
enable stays high. These signed port integrals are outside VDD. They omit
the cost of real drivers.

The first enable level comes from the DC operating point. Subsequent
transitions are centered 500 ps before the target edge, during the
preceding high phase. The test applies [latch Liberty constraints](../readout/liberty.py)
with a 26 ps guard and requires the held enable to remain below 10% or
above 90% of supply through the entire external high pulse, including
both ramps. In the sparse run, the shortest extra stable time is
22.5 ps. The gated clock rises 90.43–90.65 ps after its external edge.
The shortest input setup and hold at the actual transmitter are
189.30 and 172.30 ps. The read has 122.0 ps of preceding margin.

**Enable timing can disqualify a correct answer.** Moving the request
transition to 240 ps before the edge still gave correct arithmetic and
met the latch setup limit. But on restart the latched enable crossed half
supply 17.9 ps after the clock rose. The checker rejects that case.
The `stable` field uses −1 for any missing valid interval.

## Check active, idle and restart slots

The `clk` source in the deck is an unloaded reference marking the expected
launch slots. `gclk` drives the circuit. The gated version uses `root` as
the continuous external clock. The checker compares the measured pulses
against the selected slots, checks D through each transmitter's 10% pulse,
then applies the [compiler audit](../compile/check.py) to the entire
transient. It checks timing pulses, data pairs, overlap, reset and stored
reads even when launches are spaced irregularly.

The 16-slot schedule launches in slots 0, 4, 8 and 12, including the same
operands twice. The dense schedule repeats a word back to back. An
additional gated run starts idle and launches in slots 1, 2, 4, 5, 9
and 10. It pauses with work in flight, restarts and checks 696 driver
events and 54 stored bits. All three schedules pass with the 500 ps
enable lead.

From `wave-physical`, run the [offline tests](README.md#reproduce) to
reintegrate the four archived current traces. For live simulations,
prepare the optimized graph and TT model inputs as for the
[power sweeps](README.md#reproduce), then run the cases sequentially.

```sh
work=$(mktemp -d)
for schedule in dense quarter; do
  nice -n 15 python3 -B -m surfing.power_opt.idle "$schedule" "$work"
  nice -n 15 python3 -B -m surfing.power_opt.idle "$schedule" "$work" --gate
done
nice -n 15 python3 -B -m surfing.power_opt.idle restart "$work" --gate
```

Run the rejected point separately. Expect exit 1 and `unsafe_gate`.
The final command rechecks all six transients and writes `idle.json`
and the four paired current files under the scratch directory.

```sh
nice -n 15 python3 -B -m surfing.power_opt.idle quarter "$work" --gate --setup 240
python3 -B -m surfing.power_opt.idle archive "$work"
```
