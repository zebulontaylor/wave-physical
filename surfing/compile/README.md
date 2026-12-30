# Simulate a lowered circuit in SKY130

Run a sequence of independent inputs through a generated pulse circuit.
The [RTL front end](../../../wave-eda/surfing/lower/) checks the registered
region, maps its combinational logic and proves the settled outputs.
[The emitter](emit.py) replaces the input and output registers with pulse
transmitters and asynchronous storage for the transistor experiment.
One clock drives every timing chain. There are no prescribed per-gate
timing pulses or arithmetic-specific settings.

## Run the adder

Start in `wave-physical` with Python 3.10+, Yosys and ngspice with KLU.
The [model loader](../sweep.py) downloads pinned SKY130 models on first use.
Each ngspice invocation needs a fresh directory.

```sh
(
    cd ../wave-eda
    python3 -B -m surfing.lower surfing/lower/add8.json surfing/lower/add8.sv
    python3 -B -m surfing.lower.examples
)
base=../wave-eda/build/surf_lower
runs=$(mktemp -d)
python3 -B -m surfing.compile "$base/add8_wave.json" "$base/add8_wave.hex" \
    --out "$runs/train"
```

Expect six consecutive launches and a `PASS` at TT. The directory contains
`run.sp`, the cell and model files, `run.log`, `trace.raw`, `meta.json`,
`results.json` and `diagnostics.json`. A failed electrical check still
writes the report and exits with status 1. Invalid inputs and detected
simulator errors return 2. A run without a complete report cannot
qualify an operating point. Use `--stage` to emit only the deck or
`--measure-only` with the original arguments to verify an existing run.

Supply any [lowered graph](../../../wave-eda/surfing/lower/) and two or
more lines of packed unsigned hex input and expected output, separated
by whitespace. The first launch and capture pins occupy bit zero. For
the adder, `01ff 100` encodes `255 + 1 = 256`. The emitter checks all
expected answers before starting ngspice. The vectors serve as an
independent arithmetic check only if their source is independent of
the graph.

Without `--read`, the checker takes the midpoint of the widest common
Q interval, rounded to the nearest ps. This describes the same burst
used to choose the read. To test transfer, [predict the delay](../../../wave-lab/reports/surfing/training/BLOCKS.md)
from the training burst, then keep that delay fixed on new operands.
For the adder above the digital search picks 141/64 periods.

```sh
python3 -B -m surfing.compile "$base/add8_wave.json" "$base/add8_wave_holdout.hex" \
    --out "$runs/holdout" --read 1586.25
python3 -B -m unittest discover -s surfing/compile
```

The offline tests inject missing pulses, bad polarity, input overlap
failures and a wrong read index. With Yosys, they also regenerate the
graphs and check the saved [area inventory](evidence/areas.json) and
pre-route deck hashes. They do not regenerate analog samples.

## Training and holdout bursts

Each row uses two six-word bursts with disjoint inputs. The read delay
comes from the [training phase sweep](../../../wave-lab/reports/surfing/training/BLOCKS.md).
The margins are the minimum sampled 10%/90% Q stability before and after
the fixed read across all six **held-out** words, in ps. These cases
use the default wire estimates.

| Block | Corner | Read (ps) | Before / after (ps) | Driver pulses | Stored bits |
| --- | --- | ---: | ---: | ---: | ---: |
| [Adder](evidence/add8_wave_tt_holdout.json) | TT | 1586.25 | 268.75 / 231.25 | 954 | 54 |
| [Adder](evidence/add8_wave_ff_holdout.json) | FF | 1031.25 | 195.75 / 167.25 | 954 | 54 |
| [Adder](evidence/add8_wave_ss_holdout.json) | SS | 4875 | 889 / 763 | 954 | 54 |
| [Four Hamming distances](evidence/small_hd_wave_tt_holdout.json) | TT | 1158.75 | 296.25 / 288.75 | 336 | 48 |
| [Four Hamming distances](evidence/small_hd_wave_ff_holdout.json) | FF | 757.8125 | 214.312 / 203.688 | 336 | 48 |
| [Four Hamming distances](evidence/small_hd_wave_ss_holdout.json) | SS | 3637.5 | 1019.5 / 992.5 | 336 | 48 |
| [64-bit parity](evidence/parity_wave_tt_holdout.json) | TT | 1406.25 | 318.75 / 296.25 | 762 | 6 |

At TT at least 16 arithmetic gates of the previous adder input were
still high throughout each new launch. The first previous result
arrived up to 115.945 ps before the new input finished encoding.
The short Hamming-distance circuit had no old gates high at some
handoffs. Correct storage alone does not establish two full words in flight.

### A faster period that fails on different data

At [580 ps TT](evidence/stress/add8_wave_tt.json) the adder passed
the training burst with two complete words in flight. The last new
transmitter rose at least 31.061 ps before the first previous result.
The [frozen digital prediction](evidence/stress/plan.json) chose
167/64 periods, or 1513.4375 ps.

All 54 [held-out reads](evidence/stress/add8_wave_tt_holdout.json)
matched at that delay. All 954 data pulses crossed half supply.
Two majority pairs, 129 and 144, failed to return low enough between
launches 0 and 1. The best simultaneous low on pair 129 was 0.230 V,
above the 0.180 V limit. The [electrical audit](evidence/stress/audit.json)
rejected the code. A shorter [540 ps training burst](evidence/stress/add8_wave_tt_540.json)
lost two internal pulses altogether, again with every stored word correct.

The shortest [sampled reset span](evidence/stress/limits.json) in
training fell from 150 ps at a 720 ps period to 25 ps at 580 ps.
Reducing the maximum step from 5 ps to
[3 ps](evidence/stress/add8_wave_tt_step3_holdout.json) confirmed both
missed resets on the held-out inputs. Pair 129 reached only 0.223 V.
At a [2 ps step](evidence/stress/no_result.json) ngspice 45.2 stopped
with a timestep error at the last breakpoint in both drain intervals.
The checker rejects these incomplete runs even if the trace reaches
the stop time.

To reproduce the held-out rejection, use the same graph as above.
Expect status 1 and two driver failures.

```sh
python3 -B -m surfing.compile "$base/add8_wave.json" "$base/add8_wave_holdout.hex" \
    --out "$runs/stress" --period 580 --read 1513.4375
```

## Count cells before placement

Run `python3 -B -m surfing.compile.area "$base/add8_wave.json"` to
count generated cells and devices from the same graph. Adding
`--optimize` to the front end emits a separate graph under
`$base/opt/`, with shared relays and three-input parity cells.
The [footprints](evidence/areas.json) include all arithmetic cells,
relays, timing chains, transmitters and receivers. They exclude
placement gaps, external registers and clock generation.

| Block | Original → optimized gates | Original → optimized area (µm²) |
| --- | ---: | ---: |
| Adder | 143 → 100 | 5512.79 → 4286.61 |
| Four Hamming distances | 32 → 20 | 2712.60 → 2322.23 |
| 64-bit parity | 63 → 36 | 5955.71 → 4767.07 |
| Four-product sum | 906 → 465 | 30294.05 → 16783.60 |

Changing the graph changes the load and the timing pulses. Repeat the
simulation, phase selection and layout. At 720 ps TT the optimized
[adder](evidence/opt/add8_wave_tt_holdout.json) and
[Hamming-distance block](evidence/opt/small_hd_wave_tt_holdout.json)
passed their held-out bursts at 1608.75 and 1091.25 ps respectively.
The [optimized four-product test](../compile_dot/) exercises the
smaller dot graph.

## Replay extracted wires

Generate a matching [placement and route](../compile_route/) for
the original graph. A routed run needs the route directory, including
its graph, cell views and `routed.spef`. From `wave-physical`, these
commands use the same adder files as above and a fresh training run.

```sh
route=build/surfing/compile_route/add8_wave
predict=../wave-lab/reports/surfing/training/predict.py
python3 -B -m surfing.compile "$base/add8_wave.json" "$base/add8_wave.hex" \
    --out "$runs/routed" --route "$route"
python3 -B "$predict" "$runs/routed" "$runs/plan.json"
delay=$(python3 -c 'import json, sys
print(json.load(open(sys.argv[1]))["prediction"]["delay_ps"])' "$runs/plan.json")
python3 -B -m surfing.compile "$base/add8_wave.json" "$base/add8_wave_holdout.hex" \
    --out "$runs/routed_test" --route "$route" --read "$delay"
python3 -B "$predict" "$runs/routed" "$runs/plan.json" \
    --holdout "$runs/routed_test" --save "$runs/audit.json"
```

The [route comparison](ROUTES.md) uses the read delay from each
original layout on all placement and guide variants of that circuit.

## Select which gates receive FAST

The [FAST search](fast_search.py) starts from a proved, leveled graph.
It builds several assignments, counts their actual cell footprints and
tests the smallest candidates first. At one fixed period a smaller area
means more results per second per mm². The search breaks area ties by
training energy. It stops when no smaller or equal-area candidate remains
or after `--max-trials` simulations (eight by default).

Run from `wave-physical`. Use the [four-product dot](../compile_dot/fast/README.md)
below or supply a graph and two disjoint bursts from the RTL front end.
`--placement-rc` needs a C++17 `g++` for the placer. Omit it to use
the default rail and timing-tree loads.

```sh
d=surfing/compile_dot
g=surfing/compile_route/evidence/partition/dot4_wave.json
w=$(mktemp -d)
python3 -B -m surfing.compile.fast_search "$g" "$d/fast/carry.hex" \
    "$d/fast/fresh.hex" "$w/search" --period 720 --compact --placement-rc
python3 -B -m surfing.compile.area "$w/search/graph.json" --fast-plan "$w/search/plan.json"
```

The [selector](fast_select.py) keeps bias on XOR and majority gates.
It can substitute a [static AND or relay](../fast_cells/README.md)
for a Weak cell that uses FAST only to recharge. The `off` profile
tries all internal relays and first-level ANDs. The other profiles
retain more timed gates. Every profile keeps direct receiver drivers timed.
For the first runt in each error class, the search walks upstream one
level of fan-in at a time. It restores timed recharge on all static
gates at the first distance where it finds any. For other gate failures
it protects the failing gate and its full fan-in. A changed assignment
returns to the candidate pool for a new training run.

`--compact` also tries bypassing one relay per chain when its input
has no other load. The compiler checks that stripping out all relays
from both graphs gives the same logic, operands, polarities and outputs.
The electrical tests still have to establish pulse overlap and reset.

In this example the first trial fails on bit 8. Restoring recharge on
relays 274 and 275 preserves the cell area and gives a 1912 ps read.
Inspect `trials.json` for the attempted assignments. The selected
`graph.json` and `plan.json` give the gate IDs, timing choices, reasons,
removed relays and frozen read. Look up an original gate in `gate_map.csv`
to find its new ID or see where a wire replaced it. Reuse the two JSON files for [placement and
routing](../fast_route/README.md). The search writes `summary.json` only
if the holdout and every `--extra-test` pass at that read. All bursts
must use disjoint sets of packed inputs. A holdout
failure ends the search. The choices cover the implemented cell types
and tested bursts. They do not establish a minimum number of FAST pins.

## Hardware and timing assumptions

Each input launches one pulse on a true or false wire, even when its
value repeats. Negation swaps those two wires at the consuming pin.
By default each gate takes its inputs from the preceding level. A
compacted graph lists each two-level connection in `relay_edges` as
`[sink_gate_id, argument_index]`, with arguments numbered from zero. Each pair
drives one or two loads, including receivers. The graph fixes the
ordering within a level and hence the assignment to timing leaves.

An optional [launch transformation](../../../wave-eda/surfing/lower/launch.py)
can give one logical bit up to four physical rail pairs. For example,
`input_bits: [0, 0, 1]` maps the first two pairs to input A and the
third to B. The [transmitter mapper](../compile_tx2/) connects A to one
dual-output transmitter and B to a single-output transmitter. Pack
the vectors using the two logical bits. The checker follows each pair
separately and uses the shared launch pulse for both copies of A.

With `capture_lead` set to 1 or 2, a receiver can take its input that
many levels before the last gate bank. This permits removing relays
at the end of short paths. Earlier arrivals can shorten the interval when all result
bits belong to the same launch. The checker still requires a single
read delay across the entire output bus.

The [Folded arithmetic cells](../cell_shrink/) and
[Narrow timing and interface cells](../autocell/) include generated
device geometry and internal capacitances. The emitter checks their
LEF and SPICE hashes against the cell measurements. Each timing chain
drives at most 32 transmitters and 64 gates per level. Wider banks
split evenly over parallel chains. Each chain uses 0.55, 0.55, 0.80,
0.95 and then 1.15 µm NMOS widths on successive inverter pairs. Local
pulse shapers drive [pruned trees](../tree/tree.py) without dummy
capacitors.

| Corner | Supply | Temperature | Default period | Maximum step |
| --- | ---: | ---: | ---: | ---: |
| TT | 1.80 V | 25 °C | 720 ps | 5 ps |
| FF | 1.95 V | −40 °C | 500 ps | 3 ps |
| SS | 1.40 V | −40 °C | 2,400 ps | 14 ps |

The ideal root has 50% duty and 30 ps ramps. Held input transitions
take 30 ps centered 70 ps after their root edge. `--corner` selects
the model and period. `--period` overrides the period in ps, and
`--step` reduces the maximum timestep. The default arithmetic library is
Folded. Use `--weak` for [reduced assistance](../boost_power/README.md)
or `--tight` for Tight cells. Both retain Narrow controls and support
dual-output transmitters. Use the same flag for `surfing.compile.area`,
[placement, routing](../compile_route/README.md) and replay. Changing
arithmetic libraries requires a new route because pin geometry changes.
The [routed comparison](../compile_energy/ROUTED.md) uses separate
extractions of the same graph.

`--high-ps` sets the root high width between half-supply crossings.
Both root phases must exceed 30 ps. `--offset-ps` moves the data ramp
center within half a period on either side of the rising root.
`--tail-cycles` sets a minimum drain interval of five periods or more
after the last root edge. The emitter also reserves time based on
the graph depth. [The duty screen](duty.py) ranks settings using
measured timing widths, launch margins and input overlap. Its default
references are the two pre-route adder and Hamming training bursts.
Use a connected transient to check each candidate.

The default deck adds 1 fF per internal rail, 3 fF per final rail and
1 fF per timing chain node. The timing tree models 25 µm branches and
10 µm pin wires as π sections. Use `--placement DIR` with a checked
preflight placement to estimate resistance to each sink and ground
capacitance from pin positions. Pass `--route DIR` for a matching
[compiled route](../compile_route/). The emitter checks the masters,
pin connectivity and SPEF data, then replaces these estimates with
distributed resistors, ground capacitances and explicit coupling.
Each external Q load remains 6 fF. Supply energy integrates VDD current
from initialization through drain and excludes ideal source drivers.

[The checker](check.py) counts half-supply crossings over the full
transient. Every active rail and timing pulse must reach 90% of supply.
Both rails must fall below 10% together between launches. Each data
rise at a timed gate must land within half a period of its local timing
pulse. A static gate must rise after its enabling inputs and within
one period of them. All
inputs of each gate must overlap at half supply and clear before the
next word starts arriving there. With routed wires the checker repeats
the rail checks at individual sink pins. It checks held data through
the transmitter pulse at 10%, including each input change between
launches. At the receiver it checks the expected rail sequence,
Q transition counts at 10%, 50% and 90%, and 20 ps of valid samples
on both sides of each read.

The read is an observation of an asynchronous latch, with no downstream
sampling flop or phase generator in the circuit. The sampled bands
cover only the simulated bursts. A positive `before_first_old_output_ps`
means the last new input pulse rose before any previous result reached
a receiver. A negative value can still coincide with old pulses that
have yet to fall.

## Check pulse detection limits

[The diagnostics](diagnostics.py) report the shortest continuous span
of low samples shared by a rail pair. One sample below 10% passes the
reset check but gives a span of zero ps. To investigate a marginal
reset or peak, reduce `--step` and rerun. Events between samples can
escape detection. The trigger estimates use half-supply crossings.
For a false AND the first false input can discharge the selected
rail. For a majority the second agreeing input enables the output.
The other operations require all inputs. `with_fast` measures the
intersection of that conducting branch and its timing pulse.
`delay` measures time from branch enable to the output rise.
Neither diagnostic proves transistor conduction or phase correction.
Only gates with complete, ordered events contribute to these estimates.

Larger input banks share the same ideal source across more timing
chains. In the [1,024-input XOR test](test_compile.py) 32 chains
drive 352 taps. Taps serving no gates still switch and draw current.
The test checks deck generation only. Simulation records both rails
and every connected timing pin, plus the receiving pins of routed
wires. Trace storage and checking memory grow with the number of
signals times the number of samples. For a large graph, use
`--stage` and short directed bursts before increasing the word count.
