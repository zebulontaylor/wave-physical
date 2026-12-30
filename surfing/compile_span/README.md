# Test early operands in a pulse circuit

[This experiment](plan.py) takes a proved, adjacent-level graph and
bypasses selected internal relays. It checks the new wiring in a separate
SKY130 transistor deck. Keep the original relays if a design needs to
retain at least 90% of each gate's measured reset interval. Both adders
below fail that experimental threshold even though every electrical
check passes on the tested words.

| Pre-route test at TT, 720 ps | Data cells | Supply pJ per word | Common active time (ps) | Common reset time (ps) | Gates below 90% |
| --- | ---: | ---: | ---: | ---: | ---: |
| [4-bit addition with carry-in](evidence/adc4.json) | 21 → 18 | 7.687 → 7.150 | 192.2 → 118.4 | 165 → 110 | 6 of 18 |
| [8-bit carry-increment addition](evidence/add8.json) | 76 → 69 | 21.445 → 20.009 | 201.6 → 98.3 | 120 → 35 | 12 of 69 |

Energy uses the six nominal held-out words in each row. It integrates
the 1.8 V supply through startup and drain, including the regenerated
timing network and 6 fF Q loads. Ideal sources and external registers
are excluded. The four-bit runs use the same 1080 ps read for two
disjoint bursts and two launch perturbations. The eight-bit test uses
the existing held-out burst alone at a fixed 1340 ps read. Over six
words it checks 54 stored bits and 564 → 522 driver events. Each word
also exercises 118 → 111 input pairs. The energy reductions of 6.98%
and 6.69% apply only to these unrouted circuits at 25 °C.

## Build and compare a pair

From `wave-physical`, use the [compiler prerequisites](../compile/README.md)
and [pinned model cache](../README.md#reproduce). Generate the source
graphs and their successful proof reports in a fresh directory.

```sh
work=$(mktemp -d)
case4=$PWD/surfing/compile_span/example
(
  cd ../wave-eda
  python3 -B -m surfing.lower "$case4/adc4.json" "$case4/adc4.sv" \
    --mapper auto --scheduler auto --optimize --score area \
    --duplicate --capture-lead 2 --out "$work"
  python3 -B -m surfing.lower surfing/lower/add8.json surfing/lower/add8.sv \
    --mapper increment --scheduler auto --optimize --score area \
    --duplicate --capture-lead 2 --out "$work"
  python3 -B -m surfing.lower.examples --out "$work"
)
```

Each command runs the original and shortened circuits sequentially.
The reports below use a 90% minimum retention, so each command exits 1.
The JSON on stdout identifies the worst surviving gate and how many
missed the threshold. A simulator or input error exits 2.

```sh
nice -n 15 python3 -B -m surfing.compile_span "$work/adc4_wave.json" \
  "$case4/train.hex" --track --holdout "$case4/hold.hex" --read 1080 \
  --retain-spacer-percent 90 --out "$work/four" > "$work/four.json"
nice -n 15 python3 -B -m surfing.compile_span "$work/add8_wave.json" \
  "$work/add8_wave_holdout.hex" --read 1340 --retain-spacer-percent 90 \
  --out "$work/eight" > "$work/eight.json"
```

Each subdirectory contains the deck, models, raw trace, log and full
electrical report. Repeat a command with `--measure-only` to recheck
those files and try a different retention threshold. Omitting the
threshold still requires strictly positive common intervals. A passing
comparison exits 0. Run `python3 -B -m unittest discover -s surfing/compile_span`
to check the rewrite, pin wiring and aperture logic. With Yosys, the
tests also regenerate the two source graphs and all ten deck digests.

## Which relays can be removed?

The [ordinary graph validator](../compile/emit.py) still requires unit
edges. The adapter checks the source digest and selected proof in the
[lowering report](../../../wave-eda/surfing/lower/README.md), then
replays its own certificate. The certificate lists omitted source IDs
in ascending order and binds both graphs by digest. Each omitted
`sbuf` is an identity or rail swap. Substitution composes the two
polarity flags with XOR and renumbers the surviving pairs. Outputs
keep their original drivers, levels and polarity. Every pair still
drives one or two loads. The witness preserves the source's settled
logic proof. Timing requires a separate check.

A candidate must leave at least one ordinary operand on every possible
evaluation path. An XOR needs all operands, so `sxor` permits one early
pin and `sxor3` permits two. A majority can fire on any two inputs,
so `smaj` permits only one early pin. A single false input can assert
a `sand` output. Both it and `sbuf` require ordinary inputs. Apply these
limits to every consumer of a shared relay and reject an adjacent
second omission. The greedy choice follows source ID order.

## How the timing test works

The [deck adapter](deck.py) uses the original launch grouping, data
sources, timing ladder, cell libraries and drain time. Both circuits
use explicit [metal-2](../tree/tree.py) π sections on data pins.
An ordinary input gets 10 µm and a skipped level costs another 10 µm.
Each transmitter D and receiver rail also gets 10 µm. These are
per-pin estimates without extracted coupling.

The [electrical audit](../compile/check.py) checks held launch data,
rail identity, peaks, reset, timing pulses, gate input overlap, word
separation and stored Q with 20 ps guards. It checks individual sink
pins as well as drivers. The [interval check](windows.py) then finds
two intervals relative to each root edge, separately for every gate.

* During the active interval, all selected input rails and the local
  assist are simultaneously above half supply.
* Between words, the spacer is the longest consecutive sample span
  with both rails of every operand below 10% of supply.

Intersect each gate's intervals over all observed words and runs of
that circuit. The table reports the minimum width across gates.
Retention instead compares each surviving gate to its own original
interval. Gate 87 in the eight-bit circuit becomes gate 82 and keeps
only 35 of its 120 ps. The 90% threshold is an optional design target.
It does not model process variation. The 5 ps maximum simulation step
can miss shorter events.

With `--track`, odd launch-tap rising ramps move by −20 and +20 ps
in separate runs. The timing ladder, falling ramps and input data stay
fixed. In the shortened four-bit circuit, the median absolute difference
on the same rail and word falls from 39.13 ps at 27 transmitter events
to 15.42 ps at 15 receiver events. The original gives 39.14 and
16.42 ps. This measures the response to those perturbations, without
establishing a safe timing range.

## Estimate larger circuits

Omit the vectors to count cells and their LEF footprint without running
ngspice. These examples use the same lowering switches above with
`increment` for the [RV32 operation](../../../wave-rv32/surfing/exec/operation.sv)
and `auto` for the [dot and tile](../../../wave-eda/surfing/lower/README.md#choose-a-mapping).
Pass the resulting graph to `python3 -B -m surfing.compile_span GRAPH.json`.
Use `--report FILE` if its proof report is outside the adjacent `reports/`
directory. The counts include regenerated timing and interface cells
in the area column. None of these three rows has a timing or energy result.

| Source | Data cells | Relays | Occupied area (µm²) |
| --- | ---: | ---: | ---: |
| [RV32 add/subtract](evidence/rv32_surf_operation.json) | 745 → 673 | 548 → 476 | 27,331 → 25,597 |
| [Four-product dot](evidence/dot4_wave.json) | 242 → 226 | 58 → 42 | 10,978 → 10,580 |
| [2×2 tile](evidence/tiled_wave.json) | 968 → 904 | 232 → 168 | 43,912 → 42,321 |
