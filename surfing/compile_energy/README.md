# Select a logic library by measured energy

For extracted interconnect, [compare routed profiles](ROUTED.md).
For a block with input latches and output flops,
[measure a registered stream](STREAM.md).
The commands below compare generated cells with estimated wires.

Run the same compiled graph with Folded logic and one or more generated
libraries. The [search](search.py) compares total TT supply energy over
the same training words. A failed internal pulse check disqualifies the
burst even if all Q bits match. The search saves the lowest passing
energy, cell area and read delay in `selection.json`, then runs disjoint holdout
words with the chosen circuit and read. A failed holdout exits 1.

From `wave-physical` with the [compiler prerequisites](../compile/README.md),
run

```sh
work=$(mktemp -d)
(
  cd ../wave-eda
  python3 -B -m surfing.lower.examples --out "$work"
  python3 -B -m surfing.lower frontend/small_hd.json ../wave-array/rtl/small_hd.sv \
    --mapper auto --scheduler auto --score energy --out "$work"
)
nice -n 15 python3 -B -m surfing.compile_energy.search \
  "$work/small_hd_wave.json" "$work/small_hd_wave.hex" "$work/small_hd_wave_holdout.hex" \
  "$work/search" surfing/boost_power/weak.lef
python3 -B -m unittest surfing.compile_energy.test_energy
```

Expect `weak` at a 1,082 ps read. Training reports go to
`$work/search/trial_0/results.json` and `trial_1/results.json` and the
final check to `$work/search/holdout/results.json`. Each LEF needs the
matching SPICE and generated JSON with the same basename. The
[adapter](profile.py) checks device and layout evidence and the pin order
before replacing the logic cells. This is a pre-route comparison.
Changing the transistor library requires a new placement and extraction.

## Supply energy per correct result

Each [holdout](evidence/) has six launches at 720 ps, TT, 360 ps high,
70 ps data offset, 5 ps maximum step and 6 fF on each Q output. Each burst
passed the [rail and receiver checks](../compile/check.py). The [Folded
controls](../compile/evidence/opt/) and [weaker cells](../boost_power/weak.json)
use the same optimized graphs. The [parity comparison](../../../wave-eda/surfing/energy/README.md)
keeps the library fixed and changes the mapped graph.

| Graph and logic | Cell area (µm²) | Read (ps) | Burst pJ/result | Occupied pJ/cycle | Tail pJ |
|---|---:|---:|---:|---:|---:|
| Adder, Folded | 4,287 | 1,608.75 | 26.911 | 26.931 | 14.214 |
| [Adder, weak](evidence/weak_add_test.json) | 4,071 | 1,577 | 16.847 | 16.880 | 8.155 |
| Hamming distance, Folded | 2,322 | 1,091.25 | 9.108 | 9.133 | 1.015 |
| [Hamming distance, weak](evidence/weak_test.json) | 2,322 | 1,082 | 8.139 | 8.163 | 0.972 |
| [Dot, Folded](../compile_tx2/evidence/tt720_holdout.json) | 10,978 | 1,792 | 64.632 | 64.388 | 35.151 |
| [Dot, weak](evidence/weak_dot_test.json) | 10,483 | 1,787 | 45.226 | 44.918 | 25.567 |
| [Parity, optimized](evidence/prior_test.json) | 4,767 | 1,257 | 18.760 | 18.828 | 2.019 |
| [Parity, packed](evidence/packed_test.json) | 4,742 | 1,262 | 18.516 | 18.595 | 2.024 |

The weak cells reduced energy by 37.4% on the adder, 30.0% on the dot
and 10.6% on Hamming distance. Areas sum arithmetic, interface and timing LEFs.
The [current partitions](evidence/intervals.json) include initialization,
fill and the tail after the final launch period. There are no extra
drain clocks. Occupied cycles start on the first root edge at or after
the first valid read and end one period after the final launch. That
leaves three complete intervals for the adder and dot, and four for
the other graphs. Run `python3 -B -m surfing.compile_energy.intervals DIR` on a
passing simulation directory to partition its original samples.

These bursts measure the transmitter-to-latch circuit. The supply
excludes ideal input sources, external registers, clock generation
and stall handling. Use [matched registered measurements](../matched_power/README.md)
for comparisons with a pipelined reference.

## Combine launch sharing and library selection

Generate the four-product reduction with two output pairs per transmitter
and allow each receiver to tap up to two levels early. The arithmetic
proof and launch equivalence check run before deck generation. The
electrical check still requires a common read across all ten bits.

```sh
(
  cd ../wave-eda
  python3 -B -m surfing.lower frontend/dot4.json ../wave-array/rtl/dot4.sv \
    --mapper auto --scheduler auto --score energy --duplicate --capture-lead 2 \
    --out "$work"
)
nice -n 15 python3 -B -m surfing.compile_energy.search \
  "$work/dot4_wave.json" "$work/dot4_wave.hex" "$work/dot4_wave_holdout.hex" \
  "$work/dot_search" surfing/boost_power/weak.lef
```

The graph uses 32 double transmitters, 58 relays and 184 logic gates.
The [training run](evidence/weak_dot_train.json) selected a 1,787 ps read.
The [holdout](evidence/weak_dot_test.json) stored all 60 expected bits at
that delay, with a common read window of 1,632.5–1,942.5 ps. Compared with
the [335-gate automatic graph](../compile_dot/evidence/auto_holdout720.json)
at 84.735 pJ per result, launch duplication, earlier output taps and the
library change together saved 46.6% on the same six words.

## Reproduce the graph model

The [probe driver](./__main__.py) measures the supply of each family
using [zero-volt probes](../power_opt/sense.py). It checks the sum against
VDD at every sample and over the burst. The [two-output transmitter
fixture](fixture.py) includes one- and two-load pairs. With the same
`$work` and vector files as above, run

```sh
(
  cd ../wave-eda
  python3 -B -m surfing.lower surfing/lower/add8.json surfing/lower/add8.sv --out "$work/base"
  python3 -B -m surfing.lower surfing/lower/add8.json surfing/lower/add8.sv --optimize --out "$work/opt"
)
python3 -B -m surfing.compile_energy.fixture "$work/tx"
for kind in base opt; do
  nice -n 15 python3 -B -m surfing.compile_energy "$work/$kind/add8_wave.json" \
    "$work/add8_wave.hex" "$work/probe_$kind" > "$work/$kind.json"
done
nice -n 15 python3 -B -m surfing.compile_energy "$work/tx/tx_bank.json" \
  "$work/tx/tx_bank.hex" "$work/probe_tx" > "$work/tx.json"
(
  cd ../wave-eda
  python3 -B -m surfing.energy.fit \
    --run "$work/base/add8_wave.json" "$work/base.json" \
    --run "$work/opt/add8_wave.json" "$work/opt.json" \
    --tx2 "$work/tx/tx_bank.json" "$work/tx.json" > "$work/probes.json"
  cmp "$work/probes.json" surfing/energy/probes.json
)
```

The saved coefficients use ngspice 45.2. Other versions can change the
raw sample hashes. The [model](../../../wave-eda/surfing/energy/README.md)
uses only the transmitter coefficient from the last fixture.

To characterize the [Weak model](../../../wave-eda/surfing/energy/README.md#weak-arithmetic),
add `--weak` to all three `surfing.compile_energy` commands above and use
fresh run directories. Use the same `surfing.energy.fit` command with
the resulting three JSON files and compare against
`surfing/energy/weak_probes.json`. Each calibration uses both adder
mappings and one independent TX2 probe. The current sum includes
precharge, output, keeper, assist, bias, clocks and I/O.

The [Weak dot placement](evidence/routed/dot_tx2_plan.json) uses 387
cells and 10,482.5536 µm² of drawn cell area. To reproduce the placement
without starting OpenROAD, first generate the dot as above. Then run

```sh
python3 -B -m surfing.compile_route "$work/dot4_wave.json" "$work/dot4_wave.hex" \
  "$work/dot_plan" --weak --optimize --seed 37 --inputs-only
cmp "$work/dot_plan/preflight.json" surfing/compile_energy/evidence/routed/dot_tx2_plan.json
```

This file records placement and pin checks only. It supplies no
extracted interconnect or routed timing evidence.
