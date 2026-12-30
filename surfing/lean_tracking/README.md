# Do data and timing move together?

The [480 ps test](tt480.json) delivers the correct six dot products
under five assignments of transistor thresholds. The same 1,500 ps read
works in all five transients. With slower data and faster timing, the
late carry gets 87.8 ps of assistance instead of 167.4 ps. At
[440 ps](tt440.json) the same mismatch leaves 39.2 ps. The carry no
longer sets the receiver and three stored bits are wrong.

## Experiment

[The dot](design.py) contains the first ten outputs of the
[trimmed tile](../lean), their complete arithmetic fan-in and the
corresponding six input words. The graph has 70 ANDs, 6 XORs,
54 three-input XORs, 54 majority gates and 62 pulse relays.
All five data cell types use the [inset extraction](../dense/inset.spice).
A transistor-level timing spine feeds twelve tap shapers, each with a
[distribution tree](../tree/tree.py) and explicit wire RC. The two
launch inverter pairs use 0.8 µm NMOS devices and the remaining twelve
pairs use 0.95 µm devices.

The standalone dot uses 32 `surf_tx2` transmitters and 10 storage
receivers. The full tile shares 64 `surf_tx4` transmitters among four
dots. The standalone transmitter drives two output pairs and sizes
their inverters to 1.25 µm. The tile drives four pairs at 0.95 µm.
The timing tree at launch also has a different load. The dot measures
sensitivity of a complete arithmetic cone. Its timing cannot qualify
the full tile.

The supply is ideal at 1.8 V with TT models at 25 °C. The timing
network and I/O use schematic transistors. Data rail loads include
1 fF of estimated wire capacitance or 3 fF at a receiver. Q drives
6 fF. The root pulse has a 50% duty cycle and 30 ps ramps. Each changing
input ramp lasts 30 ps, centered 70 ps after its root edge. Every
offset trial at a given period uses exactly the same devices, wires,
sources and read phases as its nominal control.

### Threshold shifts

A positive 25 mV assignment means `delvto` of +0.025 V on NMOS and
−0.025 V on PMOS. A negative assignment reverses both signs.
[The inverter control](sign.py) drives a 20 fF load at 0.95/1.90 µm
NMOS/PMOS widths. With only PMOS changed, rising delay was 71.378,
69.139 and 67.045 ps for −25, 0 and +25 mV of `delvto`. With only NMOS
changed, falling delay was 56.595, 54.780 and 53.063 ps for +25, 0 and
−25 mV. Each is the first 50% crossing delay. Both input pulses gave
the same speed ordering.

| Scope | NMOS | PMOS | Assignment |
|---|---:|---:|---|
| Arithmetic | 2,252 | 844 | Data, including keepers, recharge, assist and output devices |
| All relays | 372 | 248 | Data, including the four added terminal delays |
| Spine, taps, end loads, branches and leaf drivers | 127 | 127 | Timing |
| Transmitters and receivers | | | Nominal in every trial |

ngspice prints each of the 3,970 changed device parameters before the
transient. The checker requires every device name and value to match
and saves a digest of the observed assignments. These deterministic
group offsets probe tracking. There is no spatial correlation model,
random sampling or yield estimate. The [full-tile row split](../lean_ocv)
instead varies only operand-driven evaluation NMOS devices.

## Tracking at 480 ps

Each case passes all 1,860 data pulses, 1,668 timing leaf pulses and
60 stored-bit checks. All voltage tests use the [tile criteria](../lean).
The table gives signed threshold assignments in mV and times in ps.
The overlap column measures how long all three inputs of bit 7 and its
local assist simultaneously exceed half supply on the all-ones launch.
Width is the resulting positive pulse at gate 301.

| Data | Timing | Overlap | Width | Common Q interval | Guard before / after at 1,500 |
|---:|---:|---:|---:|---|---|
| 0 | 0 | 167.375 | 222.098 | 1422.5–1582.5 | 77.5 / 82.5 |
| +25 | +25 | 157.540 | 213.229 | 1477.5–1622.5 | 22.5 / 122.5 |
| −25 | −25 | 172.722 | 225.940 | 1377.5–1547.5 | 122.5 / 47.5 |
| +25 | −25 | 87.833 | 129.462 | 1457.5–1592.5 | 42.5 / 92.5 |
| −25 | +25 | 208.872 | 257.344 | 1427.5–1587.5 | 72.5 / 87.5 |

On the slower-data, faster-timing run the last required input rises
40.847 ps later and the assist rises 34.611 ps earlier. The pulse
still reaches 1.827 V. Across all level-11 gates the change in
output-rise time relative to the assist spans +22.250 to +80.190 ps.
With both groups slowed together this range shrinks to −1.130 to
+13.576 ps. The archived `minus_nominal` comparisons pair ordered 50%
crossings and list any gates excluded for a changed event sequence.

Reserving 20 ps on each side of every 10/90% Q interval leaves a shared
read range of **1497.5–1527.5 ps**. At 1,510 ps the smallest measured
guards are 32.5 ps before and 37.5 ps after. At 1,520 ps they are 42.5
and 27.5 ps. A 1,540 ps read leaves just 7.5 ps afterward in the
co-fast case. The 1,440 ps three-period read passes only the co-fast
case. These reads reuse each transient. They exclude capture-clock
generation, flip-flop setup and hold, supply variation and routed
interconnect.

## Shorter periods

At 440 ps the nominal dot's weakest timing pulse is 1.61902 V,
just below the 1.62 V target. Eight leaf pulses miss the limit.
All six stored words still read correctly. The full tile's
[six-word run](../lean/traces/tail3_w095_inset_gds_tt_440_d70_s180.json)
clears that limit by 0.8 mV with its different launch network.

With slow data and fast timing every leaf clears 1.659 V at 440 ps.
The assist for bit 7 falls 39.239 ps after the last input arrives.
The positive pulse peaks at just 0.300 V in the following half
period. Three other data pulses cross half supply but miss 1.62 V.
Moving the receiver clock cannot recover the missing pulse.

The opposite shift produces 368 weak timing pulses on 128 leaves and
seven failed relay resets. The repeated zero at bit 0 still leaves
0.560 V on the relay pair at gate 304 at its best joint low sample.
At the next relay, gate 309, the observed sequence is `0101` for a
requested `001011`. The first two zeros and the last two ones merge.
All 60 static Q samples match at 1,500 ps. Checking pulse identity
and storage transitions detects the lost transactions.

At [460 ps](tt460.json) the slow-data case recovers the bit-7 pulse
with 68.883 ps of overlap. The pulse reaches 1.643 V and lasts
96.489 ps above half supply. A 1,500 ps read has just 7.5 ps of
guard before it. Moving the read to 1,520 ps gives 27.5 and 52.5 ps
of guard and passes all pulse checks. With fast data and slow timing
the 1,520 ps Q guards are 92.5 and 47.5 ps, but five relay resets
fail. Gate 309 reaches only 0.621 V at its best low sample before
the final launch. Increasing spacing to 480 ps with the same duty
cycle restores all resets. Across that run the highest residual drops
to 0.107 V.

## The eight-word bit-18 failure

[The second stimulus](witness.py) keeps the two launch predecessors
of a difficult carry from the full-tile experiment. The selected dot
uses bits 0–15 and 48–63 of the 64-bit input. Its graph is identical
to the first dot after renumbering. The output sequence is 448, 154,
256, 187, 20, 150, 67, 58. At the third launch, gate 308 on the
standalone dot and gate 1231 on the full tile must issue the positive
pulse for bit 8 of 256. This is bit 18 of the packed tile result.

The table uses 50% crossing times in ps relative to that launch.
The last input is the carry out of a majority gate. The other two
inputs are earlier negative relay pulses. Overlap counts the part of
the three-input intersection inside the local timing pulse.

| Period | Transmitter | Carry ready | Assist ends | Overlap | Output width | Peak (V) | Q reaches 90% |
|---|---|---:|---:|---:|---:|---:|---:|
| [440](witness440.json) | TX2 dot | 1201.022 | 1305.397 | 104.375 | 140.796 | 1.845 | 1498.334 |
| 440 | TX4 tile | 1236.669 | 1305.194 | 68.525 | 63.732 | 1.335 | No edge |
| [460](witness460.json) | TX2 dot | 1185.544 | 1315.165 | 129.621 | 167.541 | 1.871 | 1479.005 |
| 460 | TX4 tile | 1213.140 | 1315.003 | 101.863 | 128.272 | 1.842 | 1511.000 |
| [480](witness480.json) | TX2 dot | 1177.703 | 1323.034 | 145.331 | 184.334 | 1.872 | 1469.581 |
| 480 | TX4 tile | 1198.640 | 1322.976 | 124.336 | 159.027 | 1.867 | 1492.909 |

At 440 ps the assist ends within 0.21 ps of the same time in both
circuits, while the full-tile carry arrives 35.647 ps later. Its
positive output crosses 50% only 4.404 ps before the first input
falls. The pulse never sets Q18. All timing leaves in the
[full-tile experiment](../../../wave-eda/surfing/inset/tail440_witness_samples.json)
pass the voltage target. The measured shortfall here is available
assist time after the data arrives. Both experiments use estimated
wire loads, so they cannot apportion this delay to routed interconnect.

A faster launch can also reduce reset time. At 480 ps the last two
negative pulses on the early relay feeding this XOR have an 80.447 ps
gap at half supply in the dot, versus 92.163 ps on the tile. The dot
misses three resets on this pair, with a worst residual of 0.264 V.
The [full tile](../../../wave-eda/surfing/inset/tail480_witness.json)
has no missed resets and its guarded read interval includes 1,520 ps.
The 460 ps dot has five missed resets and the full tile has seventeen.
At 440 ps the dot merges repeated pulses on this relay. These results
bound the six-word measurements above. A successful stored word or
one strong carry does not establish correct recovery.

## Reproduce the measurements

From `wave-physical`, run the following offline regression to check the
deck and library hashes, sign measurements, shift assignments and
readings against the recorded crossings.

```sh
python3 -BS -m unittest surfing.lean_tracking.test_tracking
```

The following commands use ngspice 45.2 with the [pinned
models](../models.sha256). They replace raw traces in
`build/surfing/lean_tracking` and put JSON reports there. The maximum
time step is 5 ps on a dot and 1 ps on the inverter test. Drop
`--simulate` to remeasure matching traces. The optional `--tile`
argument reads the [full-tile crossing archives](../../../wave-eda/surfing/inset)
to add the `tx4` comparison.

```sh
for period in 480 460 440
do
    python3 -BS surfing/lean_tracking/run.py "$period" --simulate
    python3 -BS surfing/lean_tracking/witness.py "$period" --simulate --tile ../wave-eda/surfing/inset
done
```

In each JSON trial, `accepted` applies the complete check at 1,500 ps
and `at_1520.accepted` repeats it at 1,520 ps. The `read_controls`
list reports storage checks separately. Its `guarded` field alone
does not test internal pulse recovery.
