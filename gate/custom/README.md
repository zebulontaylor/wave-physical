# Test a new wave block with supplied answers

Pass a [frontend manifest](../../../wave-eda/frontend/README.md#define-the-region)
and a text file of input and answer pairs to [the gate exporter](../trial.py).
The same data drives fixed-period tests and the [calibrated bench](../../closedloop/README.md).
The clock selector uses measured delays. The answers check the chosen launch
index and result independently of clock selection.

Use one rising-edge `clk`, a top ending in `_wave`, one input register per
launch bit, combinational logic and one output register per capture bit.
List every data port. Each bank can contain 1–64 bits in total. Use scalars
or descending vectors `[width-1:0]`. The exporter accepts the SKY130 cells
and routed connections supported by the [gate models](../models.py).

## Pack the vectors

For the [binary dot product](../../../wave-lab/examples/binary_dot/binary_dot.json),
the first six lines are

```text
launch a:8 b:8 bias:3
capture result:4
0ff00 0
7ffff f
755aa 7
05555 8
```

The first two lines list whole ports as `name:width` in the manifest's
`launch` and `capture` order. In both words, the first port occupies the
least significant bits. The example packs `{bias, b, a}`, so `755aa`
drives `a = 0xaa`, `b = 0x55` and `bias = 7`.

Follow the headers with exactly 10,000 rows. Each row holds two unsigned
hexadecimal values separated by whitespace, with 1–16 digits each and
no prefixes or comments. The second value is the result for the input
**on the same row**. The bench applies the capture latency. After drain
and recalibration it repeats the first four rows, so choose those words
to exercise changes at restart.

The exporter rejects reordered ports, out-of-range values and conflicting
answers for the same input. At least two distinct answers must occur in
the first 9,999 rows so the bench can distinguish the two launch indices.
Generate the expected values with an independent trusted model. The checker
can detect disagreement with that model but cannot verify its arithmetic.

## Run the example

From `wave-physical`, use Python 3.10+ and Yosys to verify the interface
and words before routing.

```sh
mkdir -p build
work=$(mktemp -d build/custom_XXXXXXXX)
example=../wave-lab/examples/binary_dot
python3 -B "$example/vectors.py" > "$work/words.txt"
python3 -B ../wave-lab/scripts/custom.py --check-only --rtl "$example/binary_dot.sv" \
  --manifest "$example/binary_dot.json" --vectors "$work/words.txt"
```

Expect 19 input bits and 4 output bits. For a failure example, reverse `a:8`
and `b:8` on the first line. Even though their widths match, the header
then disagrees with the declared packing order.

Follow the [binary dot rebuild](../../../wave-lab/examples/binary_dot/README.md#rebuild-the-example)
for routing, balancing and automatic clock selection. On the *original*
unbalanced route, you can also run a single one-cycle check. Continue in
the shell above with [the lab tools](../../../wave-lab/README.md#rebuild-the-arithmetic-experiment)
configured and set `route` to the original route directory containing
`summary.json` and `routed.v`.

```sh
trial=${work##*/}
python3 -B gate/trial.py "$route" "$trial" tt:15000:1 \
  --manifest "$example/binary_dot.json" --vectors "$work/words.txt"
../wave-lab/scripts/cae.sh wave-gate "$trial"
```

At TT 15,000 ps expect 10,000 one-cycle results on all four bits and
9,034 disagreements with two-cycle capture. For clock selection on a
balanced layout use a fresh trial name and replace `tt:15000:1` with
`--preflight`. The directional pulse check requires at least one connection
between combinational gates. If every gate drives only a capture pin, use
fixed-period tests. If a corner has an empty timing window, rebalance the
layout or change the datapath before selecting a two-cycle clock.

## Inspect the evidence

`build/gate/<trial>/manifest.json` records port widths, bit-ordered flop
instances and the hashes of the original manifest, vector text and packed
`vectors.hex`. Each packed line is `{answer, input}`, without padding
between fields. The bench loads this file with `$readmemh`. The
[CAE launcher](../../../wave-lab/README.md#run-vcs-on-cae) checks its
hash and saves a copy with the logs.

[The pin checker](../check.py) rebuilds the bank order from `routed.v`,
compares both fields of every logged launch against the packed words and
counts how many results disagree with the other launch index. It then
checks each expected receiver bit and its timing. Inspect `pin_checks.json`
and `summary.log` in the printed run directory.
