# Single-rail pulse relay

`pulse_relay` emits one high pulse for a sampled 1 and holds a sampled 0
low. Use the [HD LEF](pulse_relay.lef) for placement and the
[extracted SPICE](pulse_relay.spice) for transient simulation. The
SPICE port order is `D E FAST X vdd`, with ground at node `0`.
The LEF connects `VPWR` and `VGND` to the HD supply rails.

The [six-transistor circuit](source.spice) uses a dynamic node `g`.
With `FAST` low, a PMOS charges `g` and the inverter drives `X` low.
Raise `FAST` before `E` to release the precharge device. A high `D`
discharges `g` through the two NMOS devices while `E` is high.
The `E` device sits next to `g` and isolates it from `D` when evaluation
ends. The next falling `FAST` edge resets the output. Data must stay
valid throughout evaluation. A brief high on `D` while `E` is open can
discharge `g` even if `D` falls before the aperture closes.

A weak NMOS controlled by `FAST` raises the output slightly on a zero.
Its 0.50 µm gate length limits this bias while the inverter pulls down.
The remaining channels are 0.15 µm long. The dynamic node stores charge
only for the interval between evaluation and reset.

## Pulse measurements

The [isolated probe](probe.py) uses TT at 1.8 V and 25 °C, 30 ps edges
and a maximum 2 ps timestep. It launches `1, 0, 0, 1` every 820 ps.
`FAST` stays high for 520 ps. `E` rises 50 ps after `FAST` and stays
high for 200 ps. Each launch inverts `D` 80 ps after `E` falls, while
`FAST` is still high. The [measurements](probe.json) include all four
slots at each load.

| X load (fF) | E rise to X 50% (ps) | E rise to X 90% (ps) | FAST fall to X 10% (ps) | Largest zero (V) |
| ---: | ---: | ---: | ---: | ---: |
| 5 | 73.752 | 129.473 | 110.821 | 0.09464 |
| 10 | 95.455 | 189.509 | 139.735 | 0.09456 |
| 15 | 117.194 | 245.027 | 167.446 | 0.09455 |

At 15 fF the output reaches 90% of supply 45.027 ps after `E` falls.
It remains high through the falling `FAST` edge. The zero slots stay below
0.18 V, including the transition from a preceding one. The probe also
integrates input current during each rising ramp and divides charge by
1.8 V. The resulting effective capacitances are 1.07 fF at `D`,
0.76–0.98 fF at `E` and 2.27–2.29 fF at `FAST`. These estimates
apply to the measured transitions. The [layout report](pulse_relay.json)
lists incident wiring capacitances separately from transistor loads.

## Layout and verification

The [generator](layout.py) draws one 5.06 × 2.72 µm row, 11 `unithd`
sites or 13.7632 µm². `D` and `FAST` use local interconnect.
`E` has a metal 1 landing centered at (1.610, 1.190) µm. The
dynamic node crosses the assist supply on metal 2 to leave this track
clear. `X` uses metal 1.

The generator checks Magic DRC on the drawing, reads the GDS back,
compares each extracted transistor against the source and lands all
four signal vias in a separate access fixture. The [mirrored array](abut.py)
joins like implants across empty field at the facing taps and shared
power rail. KLayout checks that four-cell array. The cell checks omit
intercell wiring and mixed-cell abutments. Use the routed transient
to check the actual timing tree, data loads and receiver window.

From `wave-physical`, run the offline tests with Python 3.10+.

```sh
python3 -BS -m unittest discover -s surfing/single_rail/pulse_cell
```

To regenerate the views and transient, follow the
[layout tool setup](../../layout/README.md#rebuild-and-check) and
[model setup](../../README.md#reproduce) first. The probe uses ngspice 45.2.

```sh
root=$(mktemp -d /dev/shm/pulse.XXXXXX)
python3 -BS surfing/single_rail/pulse_cell/layout.py "$root/layout"
flock build/surfing/spice.lock python3 -BS surfing/single_rail/pulse_cell/probe.py "$root/probe"
for ext in json lef spice; do
  cmp "$root/layout/pulse_relay.$ext" "surfing/single_rail/pulse_cell/pulse_relay.$ext"
done
cmp "$root/probe/probe.json" surfing/single_rail/pulse_cell/probe.json
```

Inspect `$root/layout/access/` for the pin fixture and `$root/probe/`
for the stimulus, logs and transient samples. The probe reads the saved
extracted SPICE view.
