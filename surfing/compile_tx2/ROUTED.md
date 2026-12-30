# Read the routed dot with held inputs

The [spread placement](../compile_route/evidence/routes/dot4_tx2_spread.json)
routes the same 387 Folded cells as the [estimated dot](README.md).
The original layout has 27,189.52 µm of wire. The coupled bench keeps
2,138 resistors, 2,767 ground capacitors and 7,057 coupling capacitors.
It uses the original extraction before any [corner adjustment](../assembly/compiled/dot4_tx2_spread.json).

The transmitter inputs change 70 ps after the root edge. The 720 ps
clock stays high for 360 ps. The training sweep selected one read
1,915 ps after launch. All ten outputs must match their arithmetic
answers with 20 ps on both sides of that read.

| TT, 1.8 V | Common Q band (ps) | Minimum old arithmetic gates high | Burst pJ/dot | Occupied pJ/cycle |
| --- | ---: | ---: | ---: | ---: |
| [Training](evidence/routed/train.json) | 1,787.5–2,042.5 | 55 | 70.382 | 70.251 |
| [Disjoint](evidence/routed/test.json) | 1,782.5–2,042.5 | 51 | 70.606 | 70.482 |
| [Stress](evidence/routed/stress.json) | 1,782.5–2,037.5 | 50 | 70.662 | 70.764 |

The [disjoint burst](../compile_dot/dot4_wave_holdout.hex) passed all
60 stored bits. The last new transmitter crossed half supply at least
296.196 ps before the last old receiver input. On the fourth launch
it crossed **7.251 ps after** the first old receiver input. Several
old gates remained active throughout every launch. The receiver inputs
can already be arriving while the new transmitters are still rising.

The [nine-word stress burst](../compile_energy/evidence/registered/stress.hex)
passed all 90 stored bits. Its [narrowest reset](evidence/routed/stress_diagnostics.json)
had just two low samples spanning one 5 ps step, on the `t149/n149`
driver pair and at gate 187. The worst joint trough was 175.07 mV,
only 4.93 mV below the 180 mV limit. This nominal pass leaves little
margin for perturbations of those wires or the clock width.

The [current intervals](evidence/routed/intervals.json) start on rising
root edges. Occupied measurements start at interval 3, after the first
valid read. Burst energy includes initialization and final settling.
The ideal input drivers and root clock source lie outside the measured
supply. See the [registered dot](../compile_energy/STREAM.md) for a
separate circuit with input latches and output flops.

## Repeat the coupled transients

From `wave-physical`, unpack the archived extraction into a fresh
directory. These commands use one simulator at a time.

```sh
work=$(mktemp -d)
g=surfing/compile_route/evidence/partition/dot4_wave.json
v=surfing/compile_dot/dot4_wave
tar -xJf surfing/compile_route/evidence/routes/dot4_tx2_spread.tar.xz -C "$work"
route="$work/dot4_tx2_spread"
nice -n 16 python3 -B -m surfing.compile "$g" "$v.hex" --route "$route" --out "$work/train"
nice -n 16 python3 -B -m surfing.compile "$g" "${v}_holdout.hex" --route "$route" \
  --read 1915 --out "$work/test"
nice -n 16 python3 -B -m surfing.compile "$g" surfing/compile_energy/evidence/registered/stress.hex \
  --route "$route" --read 1915 --out "$work/stress"
python3 -B -m unittest surfing.compile_energy.test_routes
```

Each run writes `results.json` and `diagnostics.json`. The offline tests
rebuild each deck, match its hash and reintegrate the archived VDD samples.
