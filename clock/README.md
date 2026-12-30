# Time the calibration controls

The [controller](../../wave-array/calibration/README.md) requests a preset on
a 10 ns reference. Its bridge synchronizes the run signal and tracks pending
results on the raw tile clock. The [standalone routes](results.json) measure
the cost of these two blocks separately from the [sensor](../sensor/README.md),
the tile and the external clock source and gate.

| Block | Flops | Mapped sequential / combinational (µm²) | Routed before fillers (µm²) |
| --- | ---: | ---: | ---: |
| `wave_clock` | 22 | 440.42 / 529.26 | 1,027 |
| `wave_clock_bridge` | 5 | 100.10 / 36.28 | 164 |

The 1,191 µm² sum includes both clock trees. When using the joint controller
and sensor layout, add only the bridge to that layout.

## One-cycle limits

Each entry is the minimum period in ps at nominal delays, ±1% and ±5%.
The final two columns give the smallest hold slack across those three runs.

| SKY130 HD | Controller | Bridge | Controller hold (ps) | Bridge hold (ps) |
| --- | ---: | ---: | ---: | ---: |
| TT | 1802 / 1823 / 1907 | 697 / 706 / 740 | 391 | 355 |
| FF | 1004 / 1013 / 1062 | 445 / 450 / 473 | 241 | 217 |
| SS | 7612 / 7696 / 8033 | 2942 / 2946 / 3051 | 1553 | 1477 |

[OpenSTA](measure.tcl) propagates the clock through each extracted tree.
Each period covers register setup and both clock pulse widths at 50% duty.
Setup, hold and pulse checks each include 20 ps uncertainty.
The sensitivity runs apply `set_timing_derate` to early and late delays
on clock and data paths with OpenSTA's clock reconvergence correction.
All corners reuse one SPEF per block. These synthetic derates do not
characterize a process distribution or qualify an arithmetic tile.

## Check the interface

The timing runs use 100 ps input transitions and 3 fF external load per
output. In `corners.<library>.<derate percent>`, each synchronous input lists
signed setup and hold in ps. A transition from cycle `n` must arrive at
least `hold_ps` after rising edge `n` and at least `setup_ps` before `n+1`.
For example, at SS with ±5%, controller `rst` can change 923–7525 ps after a
nominal reference edge. Apply reset across a rising edge of each clock,
including the raw bridge clock. Meet its timing separately in each domain.
Drive `recalibrate` synchronously to the reference.

The 18 controller and four bridge register-to-register endpoints include the
second synchronizer stages. The first stages of `clk_locked`, `drained` and
`run` receive asynchronous inputs. Their input timing and metastability
rates remain uncharacterized. The two tap inputs feed controller registers
directly. Use the [joint sensor route](../sensor/README.md) to check their
timing and the outgoing probe with actual interconnect.

Output times bound arrivals after a rising edge at the block clock port.
The [bench](../closedloop/source.sv.in) samples `launch_enable` and `drained`
at the falling edge. At FF with ±5%, the later bridge output arrives by
484 ps. The [tile_joint2 preset](../../wave-lab/reports/calibration/tile_joint2/table.json)
allows a shortest high phase of 1543 ps. After 20 ps uncertainty that leaves
1039 ps for external wiring, gate logic, setup and skew. The gate, pulse
delivery, request bus capture, source lock and tile I/O need separate
implementation and timing checks.

## Reproduce the measurements

From `wave-physical`, run the offline tests with Python 3.10+.

```sh
python3 -B -m unittest discover -s clock
python3 -B -m unittest discover -s scripts -p test_pulse.py
```

For new layouts, configure [routing](../route/README.md), put Yosys and
OpenSTA on `PATH` and choose an unused build name.

```sh
clock/run.sh example
```

The script maps each top at TT and uses the shared route lock and a
100 µm square core per block. It checks mapped-to-routed equivalence,
annotation, electrical limits and path coverage before writing
`build/clock/example/results.json`. To repeat just the proofs and timing,
run `python3 -B clock/report.py --build build/clock/example`. Inspect
`route/<top>/<library>/<derate percent>/` within that build for
`paths.tsv`, `critical.rpt`, `pulse.rpt` and `outputs.rpt`.
