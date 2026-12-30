# Drive a registered route through a SKY130 HD clock pair

Use [powered.py](powered.py) to measure the clock source separately
from [direct-port timing](README.md). Start with a routed registered
circuit. A three-clock probe sets one fixed delay and duty correction.
A second transient checks those values without tracking measured
edges, changing the placement or choosing a new schedule.

## Run the Hamming comparison

From `wave-physical`, set up [ngspice](../README.md#reproduce) and
the [registered Hamming route](ROUTING.md). Run the following commands
in Bash. Each uses a fresh output directory.

```bash
work=$(mktemp -d)
python3 -B -m surfing.compile_io.bursts small_hd_wave "$work/words"
hd=(../wave-eda/build/surf_lower/small_hd_wave.json "$work/words/holdout.hex"
    --route build/surfing/compile_io/small_hd_wave --period 650 --phase-ps=-185)
nice -n 15 python3 -B -m surfing.compile_io.powered "${hd[@]}" \
  --screen --out "$work/hd-screen"
nice -n 15 python3 -B -m surfing.compile_io.powered "${hd[@]}" \
  --apply-screen "$work/hd-screen/results.json" --out "$work/driven"
```

To use a passing, routed `surf_block.py --registered` run instead,
replace the graph, vectors, route and schedule arguments in both
commands with `--run RUN_DIR`. The tool checks the saved training
setting, vectors, graph, SPEF and regenerated deck against the recorded
hashes. It uses the selected training words even if the lab run
includes a holdout. Keep the original files available.

Use `--stage` to stop at the generated deck and `--measure-only` to
recheck a completed transient. Specify `--insertion-ps` and
`--source-high-ps` together for a fixed schedule without a probe.
The input phase normally shifts with the delayed root. Use
`--keep-inputs` to leave the input transitions fixed relative to the
generator. In either case the read includes the insertion allowance.

## Clock model

The [driver pair](../root_drive/README.md) uses a `clkinv_2` and
`bufinv_16`, occupying 35.0336 µm². At TT the 80 ps linear clock
generator drives 7.174 fF. The intermediate net presents 8.784 fF.
Both links include 2 fF and 20 Ω. The unplaced feeder into the
extracted block port adds 4 fF and 40 Ω. Set `--feed-ff` to change
it at 10 Ω per fF. The supply, data sources and clear remain ideal.

The probe retains the first clock buffers, their output wires and
nominal next-stage Liberty pin capacitances. Omitted coupling neighbors
are grounded. Reset drives the extracted clear net and real receiver
devices with inactive rails and a 2 fF output load. Integrating the
30 ps reset ramp's discharge current through 400 ps and dividing by
supply gives an effective load for this waveform. Each input in
`controls` reports wire capacitance, known HD pin capacitance and
any uncharacterized custom pins. Clock energy comes from a zero-volt
supply sensor on the pair. It excludes the generator.

The delay budget is the midpoint of the probe's port rise delay range,
rounded to ps. The generator high time compensates the measured
high-width loss, also rounded to ps. The checked port edges must fall
within two simulation steps of the fixed target. This is a comparison
tolerance. The connected case separately checks the clock slews,
pulse widths, local launch and capture guards, reset and every read
at its scheduled time and ±20 ps. Delays and skew remain referenced
to the generator. An input step must pair uniquely with its word
within half a period of the budgeted port edge. For a very early
input phase the search centers on that phase. Actual transmitter
pulses and both data thresholds determine the electrical margins.

## Routed Hamming at 650 ps

The [probe](evidence/powered/hamming-probe.json) selected 195 ps
insertion and 342 ps high. The [connected result](evidence/powered/hamming.json)
uses the same SPEF, eight words and two-cycle capture as the
[direct holdout](evidence/routed-small_hd-balanced/holdout/results.json)
at 1.8 V and 25 °C. Both returned 64 of 64 bits.

| Measurement | Direct port | Driven port |
| --- | ---: | ---: |
| Data phase from generator, ps | −185 | +10 |
| Read from launch, ps | 2112 | 2307 |
| Common stable interval, ps | 1822.5–2318.5 | 2017.5–2514.5 |
| Setup / hold margin, ps | 241.466 / 16.571 | 288.263 / 17.186 |
| Transmitter lead / trail margin, ps | 41.207 / 44.742 | 45.573 / 43.525 |
| Total energy over 11 clocks, pJ | 173.345 | 178.060 |

The driven port rose at 194.446–194.606 ps with 324.677–325.417 ps
high. The largest edge error was 0.765 ps against the fixed 10 ps
tolerance. The pair consumed 5.004 pJ over the 11 clocks including
drain. Changing clock slew also changes internal energy.

[Pairing around the generator](evidence/powered/generator-pairing.json)
flagged ambiguous crossings on all 24 transmitters. The fixed 195 ps
translation assigned all 129 data changes uniquely on the same
waveform. The [capture events](evidence/powered/hamming-pins.json)
retain the original generator times.

## RV32 clock and reset loads

The [RV32 route](evidence/routes/rv32_exec.json) has 109.483 fF
of clock wire and 20 buffer inputs totaling 42.120 fF at TT. The
driver sees 155.603 fF including the feeder. The 65 data ports
range from 12.652 to 17.433 fF including HD pins. The clear wire
has 69.093 fF and the 32 receivers bring the estimated discharge
load to 193.006 fF.

At a 6200 ps period the [initial probe](evidence/powered/rv32-probe.json)
delivered only 344.126 ps high from a 380 ps generator pulse. The
[compensated probe](evidence/powered/rv32.json) delivered 380.003 ps
high and 5819.997 ps low from a 416 ps pulse. Port insertion measured
231.616 ps with 106.876/50.956 ps rise/fall slew. The first buffer
pins rose 239.411–248.396 ps from the generator. Their maximum skew
was 8.985 ps. The pair consumed 0.778 pJ per clock.

Budget 232 ps on the controller clock or check data against the actual
delayed latch gates. For example, an input arriving 538 ps after the
generator has only about 306 ps after the block clock if those paths
are unmatched. A controller must also provide the short high pulse.
The RV32 probe excludes the datapath and downstream clock tree.
It cannot qualify operation of the processor or arithmetic circuit.

From `wave-physical`, repeat the two probes on the matching RV32 route.

```bash
rv=(../wave-rv32/surfing/exec/graph.json ../wave-rv32/surfing/physical/train.hex
    --route build/surfing/compile_io/rv32_exec --period 6200 --high-ps 380
    --phase-ps=-255 --capture 1 --drain 1 --read-after-capture 1000)
nice -n 15 python3 -B -m surfing.compile_io.powered "${rv[@]}" \
  --screen --out "$work/rv-screen"
nice -n 15 python3 -B -m surfing.compile_io.powered "${rv[@]}" \
  --apply-screen "$work/rv-screen/results.json" --fanout-only --out "$work/rv-clock"
python3 -B -m unittest surfing.compile_io.test_powered
```
