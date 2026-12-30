# Simulate a replicated launch bank

Use the [compiler](../compile/README.md) with a graph from the
[launch pass](../../../wave-eda/surfing/launch_study/README.md).
The logical word width stays fixed. For example, a dot with 32 input
bits can launch 64 physical pairs through 32 `surf_tx2` cells.

Run these commands in `wave-physical` with the sibling `wave-array` and
`wave-eda` checkouts, Yosys and ngspice available.

```sh
runs=$(mktemp -d)
(
    cd ../wave-eda
    python3 -B -m surfing.lower frontend/dot4.json ../wave-array/rtl/dot4.sv \
        --mapper auto --scheduler auto --duplicate --capture-lead 2 --out "$runs"
    python3 -B -m surfing.lower.examples --out "$runs"
)
python3 -B -m surfing.compile "$runs/dot4_wave.json" "$runs/dot4_wave.hex" \
    --out "$runs/train"
python3 -B -m surfing.compile "$runs/dot4_wave.json" "$runs/dot4_wave_holdout.hex" \
    --read 1792 --out "$runs/holdout"
python3 -B -m unittest discover -s surfing/compile_tx2
```

The first two simulations each produce a `results.json`. The offline tests
regenerate the mapped graph and decks, verify hashes against the saved
results and check mixed transmitter banks through placement and clock
assignment. They do not run ngspice.

## Mapping

The [emitter](../compile/emit.py) dispatches to [this adapter](__init__.py)
when the graph has `input_bits`. For example, `[0, 1, 1, 1]` groups the
physical launch pairs as `[[0], [1, 2], [3]]` and sets `tx_bits` to
`[0, 1, 1]`. Both transmitters of bit 1 see the same held input `d1`.
The timing tree drives one pin per transmitter. A dual transmitter uses
the timing pin of its first pair, and both pairs retain separate rail
loads, probes and pulse checks. Each timing spine drives up to 32
transmitters or 64 logic cells per level. Clock routing, setup and hold
at duplicated inputs still need verification on physical wires.

## Folded dot at 720 ps

For the same circuit with coupled route parasitics, see
[the spread placement](ROUTED.md). The numbers below use estimated wires.

The [training burst](evidence/tt720.json) chooses one read near the
middle of the common Q window. The [held-out burst](evidence/tt720_holdout.json)
uses disjoint operands and keeps that delay fixed at 1,792 ps after each
root rising edge. Both bursts passed the ±20 ps checks on all 60 stored
bits. The receivers terminate at levels 9, 10 and 11, with seven, one
and two bits respectively.

| Six launches | Common Q (ps) | Before / after read (ps) | pJ per launch |
| --- | ---: | ---: | ---: |
| Training | 1,637.5–1,947.5 | 154.5 / 155.5 | 64.380 |
| Held out | 1,632.5–1,947.5 | 159.5 / 155.5 | 64.632 |

Each burst has 1,836 driver pulses and 274 timing leaves. At least
60 old arithmetic gates were high throughout every new launch.
The last new transmitter crossed half supply just 1.499 ps before
the first old receiver input in the closest handoff. This difference
is smaller than the 5 ps maximum simulation step, so the ordering is
unresolved. The settled-rail proof and Q readings alone cannot show
that every new transmitter beats the first old receiver.

These are pre-route transients at TT, 1.8 V and 25 °C using generated
Folded logic and Narrow controls. They use nominal rail loads, 6 fF on
each stored bit, 50% clock duty and data changes centered 70 ps after
the root edge. The 387 generated cells occupy 10,978.0288 µm². The
figures exclude routed wire parasitics and the external clocked I/O
banks. Use `--route` with a matching extraction to measure routed timing.
