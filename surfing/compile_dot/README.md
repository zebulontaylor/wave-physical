# Generated four-product dot

For the 242-gate mapping with dual-output transmitters, see the
[per-gate FAST and relay comparison](fast/README.md). It reports power
and results per second per mm² for the same launch rate.

The [automatic compiler](../../../wave-eda/surfing/lower/ARITHMETIC.md)
mapped [registered RTL](../../../wave-array/rtl/dot4.sv) to
[335 graph cells](automatic.json). The [selection report](evidence/mapping.json)
records the alternatives and the winning arithmetic mapping with the relay
scheduler. The [optimized generic graph](dot4_wave.json) uses the same
two 16-bit input buses and the same capture order. Both
implement the ten-bit unsigned sum of four four-bit products.

## Cell inventory

The [inventory](evidence/area.json) counts Folded logic and Narrow timing
and interface cells. Area is the sum of LEF footprints. The core footprint
also includes placement whitespace. The two specialized designs below use
different timing and launch structures.

| Implementation | Relays | All instances | Cell area (µm²) |
| --- | ---: | ---: | ---: |
| Optimized gate mapping | 227 | 651 | 16,783.5968 |
| Automatic arithmetic mapping | 151 | 497 | 13,050.0160 |
| [Specialized dot](../folded_rc/README.md) | 58 | 387 | 10,978.0288 |
| [Reduced-relay variant](../factor_graph/README.md) | 25 | 340 | 10,049.6384 |

The arithmetic mapping saves 1,711.6416 µm² of relay area, 1,716.6464 µm²
of logic and 305.2928 µm² of timing drivers. Both generated circuits have
32 transmitters and 10 receivers. The arithmetic graph has 12 data levels
and the generic graph has 13. Level counts exclude the transmitters.

## Six launches followed by a disjoint burst

These ngspice runs use TT at 1.8 V and 25 °C, a 720 ps period, 50% duty,
a +70 ps input offset and a 5 ps maximum step. Both graphs use lumped
loads of 1 fF per internal data rail, 3 fF at the receivers and 6 fF on Q.
The two tests use identical training and holdout words. The timing search
received one candidate period, duty and input offset. It selected a read
phase from training ahead of the second burst.

| Mapping and burst | Common Q band (ps) | Read (ps) | Min TX lead (ps) | Min gate overlap / gap (ps) | pJ per launch |
| --- | --- | ---: | ---: | ---: | ---: |
| [Generic training](evidence/tt720.json) | 1887.5–2262.5 | 2075 | 333.142 | 238.463 / 160.896 | 113.418 |
| [Generic holdout](evidence/holdout720.json) | 1887.5–2262.5 | 2081.25 | 334.731 | 238.869 / 141.103 | 113.539 |
| [Arithmetic training](evidence/auto720.json) | 1752.5–2197.5 | 1975 | 266.920 | 258.161 / 179.474 | 84.510 |
| [Arithmetic holdout](evidence/auto_holdout720.json) | 1747.5–2192.5 | 1980 | 266.600 | 270.469 / 169.271 | 84.735 |

Training read times are midpoints from the waveform measurements.
The [generic prediction](../../../wave-lab/reports/surfing/training/predictions/opt_dot4_wave_tt.json)
froze code 185 and the [automatic selection](evidence/selection.json)
froze code 176 on a grid of period/64. All 60 sampled bits per burst passed
with a ±20 ps guard. The [workflow summary](evidence/summary.json) gives
185.5 ps of holdout reserve after calibration allowances. Energy includes
the full simulated burst and drain divided by six launches.

TX lead measures the time from the latest new transmitter pulse to the
first prior receiver input. All five transitions in every burst had
positive lead and prior arithmetic still active. For context the
[specialized routed dot](../folded_rc/evidence/routed_tt680.json) had
119.493 ps lead at 680 ps and the
[placement estimate](../factor_graph/evidence/foldedplace720.json) had
70.392 ps at 720 ps. Both supported 1960 ps reads. Their interconnect
models differ from this lumped-load test. The comparison establishes
neither a routed frequency nor a minimum period for the generated graphs.
The [arithmetic dot route attempts](../compile_route/evidence/executions/dot4_wave.json)
left four units of global overflow at 55% target utilization. A lower-density
retry reached detailed routing but timed out at 600 seconds with 163
markers remaining.

## Reproduce

Run from `wave-physical` with the sibling checkouts and SKY130 models
described in the [compiler guide](../compile/README.md). Choose fresh
output directories.

```sh
python3 -B -m unittest surfing.compile_dot.test_dot
d=surfing/compile_dot
python3 -B -m surfing.compile "$d/dot4_wave.json" "$d/dot4_wave.hex" \
  --out build/dot_generic_train
python3 -B -m surfing.compile "$d/dot4_wave.json" "$d/dot4_wave_holdout.hex" \
  --read 2081.25 --out build/dot_generic_holdout
python3 -B ../wave-lab/scripts/surf_block.py \
  --manifest ../wave-eda/frontend/dot4.json --rtl ../wave-array/rtl/dot4.sv \
  --train "$d/dot4_wave.hex" --holdout "$d/dot4_wave_holdout.hex" \
  --auto --periods 720 --duties 500 --offsets 70 --out build/dot_auto
```

The offline test regenerates both decks and compares the recorded hashes,
footprints, burst data and overlap checks. The workflow reruns candidate
selection with the current compiler. For exact replay of the archived
arithmetic graph, use `surfing.compile` with `automatic.json`,
`--high-ps 360 --tail-cycles 6` and `--read 1980` on the second burst.
