# Dual-rail cells without a timing input

Use [static.lef](static.lef) with [static.spice](static.spice) when a
relay or AND can pass the data pulse without a local `fast` signal.
The [source](source.spice) defines the transistors. The [layout report](static.json)
gives the port order, pin positions, cell footprints and extracted
capacitances. A substitution changes the load on the preceding data
drivers and removes a load from the timing tree. Recheck both paths
with the new placement.

The two rails return to `00` between words. A relay uses two inverters per
rail. An AND uses a NAND followed by an inverter on the true rail and a
NOR followed by an inverter on the false rail. Two true pulses must
overlap long enough for `yt` to rise. Either false input can start `yf`.
If the false pulses arrive too far apart they can produce separate pulses.

| Master | SPICE ports in order | Transistors | Sites | Area (µm²) |
| --- | --- | ---: | ---: | ---: |
| `sbuf_static` | `at af yt yf vdd` | 8 | 8 | 20.0192 |
| `sand_static` | `at af bt bf yt yf vdd` | 12 | 10 | 25.0240 |

Both masters occupy the same number of 0.46 × 5.44 µm sites as their
[weak counterparts](../boost_power/weak.json). The AND adds two devices.
The area here includes taps and rails. Count the timing tree separately.

## Pulse width through a relay chain

A short delay on the rising edge can widen a pulse if the falling edge
arrives much later. That difference accumulates across successive relays
and can consume the low interval between launches. The first inverter
uses a 0.70 µm NMOS and a 1.42 µm PMOS so the internal node can recharge
quickly. The output inverter uses 1.00 and 2.00 µm devices.

The [chain measurements](probe.json) start with a 250 ps pulse on the
true rail and a 250 ps pulse on the false rail 720 ps later. Each output
drives 6 fF. The first three stages also drive the next relay's input
transistors. Only the first stage sees ideal 30 ps edges.

| Stage | True rise delay (ps) | True width (ps) | False rise delay (ps) | False width (ps) |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 76.025 | 254.252 | 77.613 | 253.567 |
| 2 | 91.406 | 251.904 | 93.822 | 250.683 |
| 3 | 91.405 | 249.594 | 93.824 | 247.834 |
| 4 | 82.666 | 249.016 | 85.131 | 246.839 |

The two interior stages shorten the pulse by 2.31–2.88 ps each. The
last relay sees a lighter load. These measurements apply to this chain
at TT. A change in input slew or fanout can change the width at every stage.

## Isolated gates

The [probe](probe.py) drives eight operand pairs at 720 ps spacing.
The 250 ps pulses have 30 ps edges and operand B leads or lags A by
up to 40 ps. The weak cells also receive a 290 ps `fast` pulse starting
10 ps before A. All times use half-supply crossings. AND delay starts
at the later true input or the first false input. Each rail drives only
the specified capacitance in this test.

| Master | Load (fF) | Rise delay (ps) | Output width (ps) |
| --- | ---: | ---: | ---: |
| `sbuf` | 12 | 73.32–75.29 | 302.16–303.59 |
| `sbuf_static` | 12 | 82.85–84.53 | 252.69–253.50 |
| `sand` | 12 | 63.17–80.55 | 263.43–341.25 |
| `sand_static` | 12 | 73.18–99.61 | 260.59–338.96 |

All cells delivered the expected pulses at 6, 12 and 20 fF. The probe
checks the selected rail, requires peaks of at least 90% of supply and
checks that both rails stay below 10% for the 10 ps before the earliest
possible next input ramp. The weak cells use their local timing pulse
to reset. A static relay follows its input width, so a later gate may
see a shorter pulse than it would from the weak relay.

## Rebuild

From `wave-physical`, run the offline checks with Python 3.10+.
These regenerate the metal routes and LEF, compare the MOS graphs and
check the saved pulse measurements.

```sh
python3 -BS -m unittest discover -s surfing/fast_cells
```

For physical regeneration, use the [Magic and KLayout setup](../layout/README.md#rebuild-and-check).
The [generator](layout.py) uses the folded row template. The AND brings
the shared PMOS drain down to a free contact track and keeps 180 nm of
well beyond the outer drain. Magic checks both layouts, GDS readback
and simultaneous pin access. KLayout checks eight touching mirrored
instances. The extracted views include junction geometry and lumped
cell capacitances.

For electrical measurements, use ngspice 45.2 and the
[SKY130 models](../README.md#reproduce). The probe uses TT at 1.8 V
and 25 °C with a maximum 2 ps timestep. Each command below writes
to a fresh directory.

```sh
root=$(mktemp -d /dev/shm/static.XXXXXX)
python3 -BS surfing/fast_cells/layout.py "$root/layout"
flock build/surfing/spice.lock python3 -BS surfing/fast_cells/probe.py "$root/probe"
for ext in json lef spice; do
  cmp "$root/layout/static.$ext" "surfing/fast_cells/static.$ext"
done
cmp "$root/probe/probe.json" surfing/fast_cells/probe.json
```

The probe saves the decks, logs and transient samples beside the
measurement file. It omits intercell wiring and uses ideal supplies.
Use a connected run to check pulse ordering, receiver capture and
energy at the requested clock period.
