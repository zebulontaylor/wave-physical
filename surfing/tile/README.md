# Connected dot product and 2×2 tile

[The generator](run.py) puts every arithmetic gate, pulse driver and
receiver in one SKY130 transient. The unsigned dot product consumes two
vectors of four 4-bit elements and produces a 10-bit sum. The tile shares
64 operand bits across four sums. The [arithmetic graph](../../../wave-array/surfing/graph.py)
places each operation one stage after its inputs. A buffer stage repeats
a pulse on the same rail.

One clock source drives a [timing chain](../pulses/chain.py) per dot.
Each pair of inverters advances the clock. A transistor pulse shaper
uses the clock and a delayed copy to produce a pulse. The
[distribution trees](../tree/tree.py) route the first pulse to
[transmitters](../io/io.spice) and the remaining pulses to the
[dual-rail gates](../cells/dual.spice). Transmitters see stable binary
data and launch one positive pulse on either the true or false rail.
All chains in the tile share the clock source. The only other ideal
sources are the supply, initial clear and binary operand drivers.

The receiver stores each event in cross-coupled NAND gates. The
[measurement](measure.py) reads each stored bit two periods after the
corresponding root edge and bounds the interval over which all bits
are within 10% of their final levels. This is a scheduled observation
of an asynchronous latch. A downstream clocked register would need
its own setup, hold and skew checks.

## Circuit assumptions

| Device corner | Supply | Temperature | Launch period | Maximum step |
| --- | ---: | ---: | ---: | ---: |
| TT | 1.80 V | 25 °C | 1000 ps | 5 ps |
| FF | 1.95 V | −40 °C | 700 ps | 3 ps |
| SS | 1.40 V | −40 °C | 3000 ps | 14 ps |

The clock has 50% duty and 30 ps edges. Each changed operand bit moves
one fifth of a period ahead of the root edge. The launch circuit drives
the connected evaluation stacks. Each internal rail has 1 fF of extra
load, each receiver input has 3 fF, and each stored output drives 6 fF.
The timing trees use π sections for 25 µm branches and 10 µm pin wires,
plus dummy loads at unused positions. These are schematic assumptions.
The simulations exclude extracted data wiring, supply impedance and
external clock and data driver energy.

The original graph uses 452 dual-rail gates across 15 levels per dot,
or 1936 gates across 16 levels in the complete tile. The tile includes
the input fanout buffers. In `v1`, each timing tree takes a contiguous
part of each level in graph order. The repair keeps this ordering.
In the grouped variants, an internal gate shares a spine with the dot
it feeds. The transmitters keep their packed input order.

| Variant | Chain NMOS width, first two pairs / remaining pairs | Data cells |
| --- | ---: | --- |
| `v1` | 0.80 / 0.80 µm | Original |
| `repair` | 0.80 / 1.15 µm | Original |
| `v1b` | 0.95 / 0.95 µm | Original |
| `grouped` | 0.80 / 1.15 µm | Original |
| `tapered` | 0.80 / 0.95 µm | Original |
| `sized` | 0.80 / 0.875 µm | [Sized for one or two loads](../cells/sizing/sized.spice) |

## What the traces check

The [reader](trace.py) retains every half-supply crossing, including
extra pulses before the first and after the last expected event.
Every root edge must generate one pulse per tap and leaf. At every gate,
one rail must reach 90% of supply and carry the expected value. Both
rails must fall below 10% together between events. The checker also
verifies the decoded output against multiplication and addition, then
checks each stored transition and the complete word at the read time.

* `levels` gives the timing range across launches and cells at each level.
  `enable_minus_fast_ps` measures the enabling input event relative to
  the gate's timing pulse. For a majority gate the second agreeing input
  enables evaluation. For an XOR both inputs must arrive. A negative
  offset means data arrived first. `data_minus_fast_ps` uses the output
  pulse instead.
* `overlap` lists old-wave gates still high throughout the next input
  rise interval. The witness pin gives one such pulse. The arithmetic
  counts exclude buffers. A positive `before_first_old_output_ps`
  means the last new input rose before any previous output rose.
* `timing.pulses` uses the first timing leaf at each level for replay.
  The physical circuit drives every leaf individually. `edges` includes
  the complete root, chain taps, input rails, output rails and stored bits.
* Where enabled, `supply_energy_pj` integrates current drawn from the
  common supply over the entire run, including startup and drain. The
  original runs omit this current vector.

The [first dot trace](dot4.json) contains four consecutive TT launches
with results 0, 900, 333 and 155. At each new input, 24 to 29 earlier
gate pulses were still high. At the last XOR and buffer level the
enabling inputs led the timing pulse by 81–195 ps. Correct values and
overlapping waves alone do not establish that assistance reduced that
spread. The [phase comparison](../review/README.md) delays selected
transmitters and measures how much of the offset survives through
the logic.

### Two missed pulses at the typical corner

A [longer pulse-model replay](../../../wave-eda/surfing/native/results/fitted.json)
flagged the last XOR for bit 8. The [connected test](witness/dot4_tt.json)
replays two four-word windows around the first and worst overlap warnings.
The expected zero rail at that XOR did not reach half supply on either
flagged launch. Both errors left bit 8 high. The other six words were
correct.

| Replay launch | Input overlap | Zero rail peak | Expected sum | Stored sum |
| --- | ---: | ---: | ---: | ---: |
| 104 | 44.886 ps | 0.874 V | 249 | 505 |
| 3552 | 39.930 ps | 0.604 V | 248 | 504 |

The [repaired chain](witness/dot4_tt_repair.json) widened the later
inverter pairs to 1.15 µm and retained the same eight words at 1000 ps.
The overlaps increased to 96.193 and 97.133 ps. The XOR produced two
zero pulses 149.083 and 149.115 ps wide, and all eight reads were
correct. Each new input arrived 45.908–61.613 ps before any output of
the previous word.

### Fast-corner counterexample

At [SS](dot4_ss.json), the same four words passed with a 3000 ps
interval. At [FF](dot4_ff.json), the unmodified 700 ps run read
0, **644**, 333 and **411**. In both errors bit 8 held its previous value.
The last XOR (`Xg474`) receives a pulse from another XOR and one from a
buffer. Both input pulses arrived in the failing words. Their high
intervals overlapped for only 35.273 and 19.106 ps at half supply.
The intended output reached 0.912 and 0.255 V respectively, below the
0.975 V threshold. The `repair` experiment keeps the same four input
words and launch period, holds the first two inverter pairs at 0.80 µm,
and widens the remaining pairs to 1.15 µm to advance later assist pulses.

[The repair](repair/dot4_ff.json) extended the two overlaps to 73.516 and
62.671 ps and returned all four sums at 700 ps. By each new input rise,
all ten previous output pulses had already risen. The falling edges
of 21–22 old pulses were still pending. This test demonstrates arithmetic
recovery and overlapping pulse tails.

With the same circuit and words at [600 ps](repair/dot4_ff_period600.json),
every new input rose 50.930–59.108 ps before the first output of the
preceding dot product. Seven arithmetic gates were still high and
four more had yet to rise. All four stored words were correct. Each
word entered its valid band at least 214.5 ps before the scheduled read
and stayed valid for at least 301.5 ps after it. These are sampled
intervals for this burst.

At [TT with a 900 ps period](repair/dot4_period900.json) the repaired
dot also returned 0, 900, 333 and 155. Each new operand pulse arrived
at least 144.976 ps before any previous output pulse rose.

The [six-word FF run](tapered/dot4_ff.json) with 0.95 µm later pairs
passed all stored words. Four of five launches arrived before the
previous word's last output rose.

The [v1b TT dot](v1b/dot4.json) tests two transitions that flip all
ten outputs, then repeats the last input. The expected and observed words
were 0, 900, 123, 552, 471 and 471. Each read was at least 382.5 ps
after the outputs entered their valid bands. The new timing chain and
different words make this a separate test from the four-word run.

### Full tile

The [v1b tile](v1b/tile.json) passed all six launches at a 1000 ps
period. A single transient drove four physical chains, 64 transmitters,
1936 dual-rail gates and 40 receivers. The measured result of each
launch matched the unsigned matrix product. The transitions from
launch 1 to 2 and from 3 to 4 each flip all 40 receiver bits.

| Launch | Sum 00 | Sum 01 | Sum 10 | Sum 11 |
| ---: | ---: | ---: | ---: | ---: |
| 0 | 0 | 0 | 0 | 0 |
| 1 | 900 | 900 | 900 | 900 |
| 2 | 123 | 123 | 123 | 123 |
| 3 | 504 | 540 | 552 | 468 |
| 4 | 519 | 483 | 471 | 555 |
| 5 | 519 | 483 | 471 | 555 |

At each transition the last new operand pulse rose 140.691–161.433 ps
before the first old output pulse. Of the old arithmetic gates, 24–27
were high and 28–32 had yet to rise. All 40 stored bits stayed in their
valid bands at least 297.5 ps before the scheduled read and 527.5 ps
after it between launches. The full burst drew 2977.86 pJ from VDD.
The period gives the tested input cadence. The burst length and
schematic wiring limit what this says about sustained throughput.

The `grouped` variant uses the repaired chain at every corner. It ran
the same six words through the same data cells. The table gives the
smallest lead of the last new input over the first previous output.
The read margins measure time in the valid voltage bands before and
after the scheduled read. The post-read margin uses launches with a
successor. The last launch only has a drain interval.

| Connected tile | Launch period | Minimum lead | Read margin before / after | Burst energy |
| --- | ---: | ---: | ---: | ---: |
| [TT](grouped/tile.json) | 900 ps | 218.860 ps | 147.5 / 602.5 ps | 2842.33 pJ |
| [FF](grouped/tile_ff.json) | 600 ps | 97.402 ps | 163.5 / 337.5 ps | 3209.86 pJ |
| [SS](grouped/tile_ss.json) | 2700 ps | 804.972 ps | 320 / 1932 ps | 2204.06 pJ |
| [TT with ±25 mV row offsets](grouped/tile_data25_timing0_split_arith.json) | 900 ps | 218.028 ps | 142.5 / 602.5 ps | 2842.85 pJ |

All four runs passed. Each six-launch tile run checks 12,000 data
events, including the transmitters, and 240 stored bits. At nominal TT,
40–42 arithmetic gates were high throughout each new operand launch
and another 40–44 had yet to rise. The four parallel dot products
accept a total of 16 element pairs per launch.

The row-offset test used the same TT circuit and input schedule.
It added 25 mV to the thresholds of 4240 arithmetic evaluation NMOS
devices in the first row and subtracted 25 mV from 4240 in the second.
All 120 output pulse rises in the first row moved later by 0.7–4.7 ps
and all 120 in the second moved earlier by 0.7–4.8 ps. These shifts
come from interpolated crossings at a maximum step of 5 ps. This
single deterministic stress establishes correct operation for that
offset pattern and burst. It gives no yield estimate or failure limit.

## Reproduce

From `wave-physical`, use Python 3.10+ and ngspice with KLU. The
[model loader](../sweep.py) fetches pinned public SKY130 model files
on first use. The offline checks use saved results. The corner table
gives the original periods. The `grouped` run uses 900, 600 and 2700 ps
at TT, FF and SS, respectively.

```sh
python3 -B -m unittest discover -s surfing/tile
python3 -B surfing/tile/check_models.py
python3 -B surfing/tile/run.py dot4
python3 -B surfing/tile/run.py tile --variant grouped
```

The [model adapter](shared.py) shares the BSIM4 bin definitions across
instances. The PDK puts them inside each transistor wrapper. The only
instance-dependent terms in those definitions multiply disabled
mismatch parameters. Geometry and junction loading remain on each
device. The model check compares the native and shared inverter outputs
and supply current at twelve size pairs per corner.

Expect `PASS` and a path under `build/surfing/tile/`. Use `--corner ff`
or `--corner ss` for other operating points and `--variant` to select
another circuit. A full tile run can take over an hour. Use `--out DIR`
for a separate build. Each build contains `run.sp`, included cells and
models, `run.log`, `trace.raw` and `results.json`. A rejected trace
returns a nonzero status and saves `failure.json`. Use `--recheck`
with the same arguments to repeat the measurement on a matching deck.

To reproduce the missing bit and compare it with the faster chain, run
these commands separately. The first exits with an error and records
the failing bit and both input pulses in `failure.json`.

```sh
python3 -B surfing/tile/run.py dot4 --corner ff
python3 -B surfing/tile/run.py dot4 --corner ff --variant repair
python3 -B surfing/tile/run.py dot4 --corner ff --variant repair --period 600
python3 -B surfing/tile/run.py dot4 --variant repair --period 900
```

### Local threshold and traffic tests

```sh
python3 -B surfing/tile/run.py tile --variant grouped --data-mv 25 --split --arith-only
python3 -B surfing/tile/witness.py dot4
python3 -B surfing/tile/witness.py dot4 --repair
```

[Threshold controls](shifts.py) write and read back BSIM4 `delvto`.
In the first command, each evaluation transistor in the AND, XOR and
majority gates sees +25 mV in the first row of dots and −25 mV in the
second. Buffers, keepers, reset paths, boost devices and clocks retain
their nominal thresholds. Omitting `--arith-only` also shifts buffer
stacks. A separate `--timing-mv` changes the threshold magnitudes of
both transistor types in the inverter pairs along the chain. With
`--split`, the signs reverse on the second half of the spines and at
the midpoint of each data level. These deterministic offsets have no
assigned probability.

The [traffic test](witness.py) reproduces the two TT failures and exits
with an error. Use `--repair` to change the later inverter widths on
the same inputs. The test checks two short windows around overlap
warnings in a longer replay. Each window contains two predecessors, the
flagged word and one successor. It records how long both enabling inputs
to the affected XOR stayed above half supply. The concatenated windows
omit the history before and between them.
