# Compare the routed tiles at transistor level

[The reference deck](reference.py) drives the same six packed operand
words as the [surfing tile](../tile/run.py) variant `v1b`. Each of the
40 outputs drives 6 fF in addition to its routed net. The clock and data
sources have 30 ps edges. The first clock rises at 200 ps. Inputs change
one fifth of a period before each subsequent launch and hold the final
word through two more clocks to drain the pipeline.

Both layouts retain their clock trees, including dummy loads. The
[registered cut](../../route/README.md#replicate-a-mapped-kernel)
has 64 launch, 60 midpoint and 40 capture flops. The compact wave has
the same launch and capture counts, stronger launch cells and 288
delay cells. Each layout uses its own
[calibrated comparison periods](../../../wave-lab/reports/calibration/README.md).

| SKY130 HD corner | Supply | Temperature | `compact_cut15` | `tile_cm3100` | Max step |
| --- | ---: | ---: | ---: | ---: | ---: |
| TT | 1.80 V | 25 °C | 3000 ps | 3200 ps | 15 ps |
| FF | 1.95 V | −40 °C | 1900 ps | 2100 ps | 10 ps |
| SS | 1.40 V | −40 °C | 12800 ps | 12400 ps | 55 ps |

## Read the six-word results

The registered tile captured all six output words at every schematic
corner. The schematic compact wave captured incorrect bits at every
corner. Its burst energy therefore includes incorrect work.

| Schematic deck | Wrong Q bits / 240 | Failed register checks | Q transition errors | Burst energy (pJ) |
| --- | ---: | ---: | ---: | ---: |
| [Cut TT](results/compact_cut15_tt.json) | 0 | 0 / 984 | 0 | 163.23 |
| [Cut FF](results/compact_cut15_ff.json) | 0 | 0 / 984 | 0 | 188.45 |
| [Cut SS](results/compact_cut15_ss.json) | 0 | 0 / 984 | 0 | 95.58 |
| [Cut TT, ±25 mV](results/compact_cut15_tt_split.json) | 0 | 0 / 984 | 0 | 163.10 |
| [Wave TT](results/tile_cm3100_tt.json) | 9 | 17 / 624 | 16 | 155.97 |
| [Wave FF](results/tile_cm3100_ff.json) | 11 | 25 / 624 | 21 | 178.27 |
| [Wave SS](results/tile_cm3100_ss.json) | 7 | 7 / 624 | 14 | 92.52 |
| [Wave TT, ±25 mV](results/tile_cm3100_tt_split.json) | 8 | 16 / 624 | 16 | 156.16 |

Each register check covers D and Q for one bit in one transaction.
A D transition can fail the voltage check even when Q captures the right
value. The transition check also flags an extra, missing or early Q edge.
The columns overlap. A lower error count in the shifted wave cannot
establish a variation margin because the nominal burst already fails.

### Why the TT result changes

The [TT wave with extracted cells](results/tile_cm3100_tt_cellrc.json)
passed all 624 register checks and every transition check at 3200 ps.
It drew 194.15 pJ. Its slowest observed Q settled 1042.5 ps after
the second capture edge at the clock root, or 7442.5 ps after launch.

The [nine failing captures](timing.json) in the schematic deck had
the expected D level half a cycle before capture. Each changed to the
following word's bit 71–183 ps before its local clock. With extracted
cell junctions and internal capacitance, the same transitions arrived
710–1696 ps after that clock. For example, the first `sums[0]` error
occurred when D rose 73 ps early. With the extracted cells D rose
1008 ps after capture. This comparison changes all cells together.
The [single-stage experiment](../../pvt/cellrc/README.md#isolate-one-delay-stage)
isolates the effect of internal capacitance on a delay gate.

At [SS, 1.60 V and −40 °C](results/tile_cm3100_ss_n40C_1v60_6700.json),
the extracted cells passed all 624 register checks and every transition
check at the revised 6700 ps period. The burst drew 152.78 pJ. The
last Q bit settled within 2400 ps of the corresponding capture root.
This deck did not test the old 3200 ps period at that operating point.

## Model the cells and wires

[The converter](hd.py) checks [pinned cell and HVT model hashes](models.sha256)
and verifies the routed Verilog and SPEF against the calibration archive.
It uses the [public HD transistor netlists](https://github.com/fossi-foundation/skywater-pdk-libs-sky130_fd_sc_hd/tree/9cb2d7cb8ed4619094263614039a61b6b2d22a88)
and the same [primitive revision](https://github.com/google/skywater-pdk-libs-sky130_fd_pr/tree/f62031a1be9aefe902d6d54cddd6f59b57627436)
and [shared BSIM4 bins](../tile/shared.py) as the surfing tile. It checks
finger counts, length sets, total width and maximum width by polarity
against the [GDS measurements](../area/hd.json). Isolated transients
check 70 combinational truth-table rows and four captures for each of
the two DFF sizes at the selected corner.

* HD cells use high-threshold PMOS devices. The primitive revision lacks
  `special_nfet_01v8`, so the four 360 nm pass devices in each DFF use
  the standard 360 nm NFET bin. This approximation can change clock-to-Q
  and the time available to capture data.
* The schematic decks estimate junctions with 0.29 µm extensions on each
  side of the gate and omit cell-internal wiring parasitics. Use
  `--cellrc` for the HD [Magic cell views](../../pvt/cellrc/README.md#use-the-extracted-views),
  which include extracted junction geometry and internal capacitance.
  Both HD views represent each antenna diode with a fixed 0.68 fF load,
  estimated from its geometry and the
  [zero-bias junction coefficients](https://github.com/google/skywater-pdk-libs-sky130_fd_pr/blob/f62031a1be9aefe902d6d54cddd6f59b57627436/cells/diode_pw2nd_05v5/sky130_fd_pr__diode_pw2nd_05v5.model.spice).
* Each routed net uses its SPEF `D_NET` total as a lumped capacitance to
  ground. This omits distributed resistance and the dependence of coupling
  current on neighboring transitions. The surfing tile uses estimated wire
  loads. The cell views alone cannot establish routed transistor timing.

With `--split`, each of the 1,916 arithmetic NMOS devices in the two
row-0 dot products gets `delvto=0.025` V. The corresponding row-1 devices
get `delvto=-0.025` V. Both banks contain 476 logic cells. Delay cells,
flops, and clocks keep their nominal models. This logical row split tests
one deterministic perturbation. It has no assigned probability or assumed
physical location.

## Run and inspect the transients

From `wave-physical`, use Python 3.10+, ngspice with KLU, and the original
`build/trials/compact_cut15` and `build/trials/tile_cm3100` routes.
The first call downloads the pinned model files into `build/surfing/`.
For example, run the nominal TT and shifted TT cases for the cut.

```sh
python3 -B surfing/reference/reference.py --trial compact_cut15 --corner tt
python3 -B surfing/reference/reference.py --trial compact_cut15 --corner tt --split
python3 -B -m unittest discover -s surfing/reference
```

Use `--trial tile_cm3100` for the wave and `--corner ff` or `--corner ss`
for the other nominal points. Each run writes a fresh directory under
`build/surfing/reference/`. Add `--reuse` to recheck an existing deck
and its raw trace. The checker rejects changes to the schedule, circuit
or model cards. A mismatch returns a nonzero exit code.

The following commands repeat TT with the extracted cell views and
exercise the revised preset for SS at 1.60 V and −40 °C.

```sh
python3 -B surfing/reference/reference.py --trial tile_cm3100 --corner tt --cellrc
python3 -B surfing/reference/reference.py --trial tile_cm3100 --corner ss --supply-v 1.60 --cellrc --step 25 --period 6700
```

After generating both TT wave traces, run
`python3 -B surfing/reference/timing.py` to reproduce [the crossing
comparison](timing.json). The script requires the archived trace
payload hashes and reports 50% crossings from half a period before
the local clock through one period after it.

[The measurements](measure.py) sample D at the local 50% rising clock
crossing and Q 90% of a period after the corresponding root edge. The
two samples bracketing each read must both meet the 10/90% voltage
limits. Launches and results use the packed input and independent
[matrix reference](../../../wave-array/surfing/graph.py). Midpoint checks
compare the captured Q with the observed D. Each output transition
between successive result reads must follow its local clock. The D
intervals and Q settling times in `results.json` are sampled observations
for this burst. They do not bound timing for other inputs.

Supply energy integrates `-VDD × I(Vdd)` from the DC operating point
through the last drain period, including both extra clocks. The report
separates the time before the first edge from the eight root-clock
intervals. It excludes energy from ideal input and root-clock sources,
calibration and external clock generation. Initial register state comes
from the DC solution. This short burst includes pipeline fill and drain
and does not measure sustained energy per product.
