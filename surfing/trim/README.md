# Size the timing inverters in a connected dot product

The [0.95 µm inverter](../layout/results.json) restores the missing carry at
SS 2040 ps and passes the pulse checks at TT 480 ps and FF 304 ps. Each spine retains
the first two launch pairs at 0.80 µm NMOS width. The [width selector](chain.py)
sets one NMOS width for the next twelve pairs and twice that width for each
PMOS. The first resized inverter still loads the preceding pair. Each width
represents a fixed circuit with no switches or calibration bits.

The 0.95 µm and [1.15 µm inverters](../layout/taper.json) each occupy
1.84 × 5.44 µm and have two transistors. Replacing 24 inverters per dot keeps
their combined cell area at 240.2304 µm². The 0.85 µm option has no measured
layout here. The [inset arithmetic cells](../dense/inset.spice) include
extracted capacitance. The timing network uses [schematic SKY130 inverters](../and.spice)
with diffusion estimates, [shapers](../pulses/chain.spice), 1 fF spine wires
and the [pruned branch network](../tree/tree.py) driving the actual gates.

## Six consecutive input words

At SS, the full-scale second input exposes a missing pulse on `t301`, the true
rail for bit 7. The 1.15 µm circuit raises `f301` at 2861.741 ps and lowers
it at 3607.474 ps after that launch. At 0.95 µm the edges move by +180.401
and +243.062 ps. At 0.85 µm the shifts are +280.425 and +385.101 ps. Both
recover the [late carry](../lean_pvt/README.md#why-a-longer-period-missed-bit-7).

| Corner and period (ps) | NMOS width (µm) | Internal pulse checks | Q read with 20 ps guard on both sides (ps) |
| --- | ---: | --- | ---: |
| [SS 2040](traces/full_ss_w1.15.json) | 1.15 | Wrong sequence at 301 | None |
| [SS 2040](traces/full_ss_w0.95.json) | 0.95 | Pass | 4390–5104.8 |
| [SS 2040](traces/full_ss_w0.85.json) | 0.85 | Pass | 4432–5144 |
| [TT 480](traces/full_tt_w0.85.json) | 0.85 | Pass | 1447.5–1507.5 |
| [TT 480](traces/full_tt_w0.95.json) | 0.95 | Pass | 1427.5–1492.5 |
| [FF 304](traces/full_ff_w0.85.json) | 0.85 | Reset miss at 302 | 921.5–953.5 |
| [FF 304](traces/full_ff_w0.95.json) | 0.95 | Pass | 900.5–941.5 |

A valid Q read alone does not qualify the circuit. At FF 304 ps and 0.85 µm,
the lowest simultaneous residual on `t302` and `n302` before the final word
was 0.200141 V, above 10% of 1.95 V. The receiver still held the correct
six words. At 0.95 µm the worst residual fell to 0.030201 V at gate 234.

[The checker](run.py) measures each read from the corresponding launch's root
rise. It intersects the sampled 10/90% stable windows for all ten receiver bits
across all six launches. A 20 ps search grid finds an interior point of any
interval wide enough for the guard. The bounds come from the raw samples.
Each file records the three-period read margins separately, along with tap and
leaf transition times, inter-pulse time below 10%, worst data-rail residual,
model hashes and transient sample hash. The read offsets are selected from
these waveforms. The test does not implement their generation or establish a
safe period for other inputs. See the [tile tests](../lean_pvt/) for the
shared transmitters and 40 receivers.

## Reproduce a row

From `wave-physical` with [ngspice](../README.md) and Python 3.10 or newer,
run the SS 0.95 µm case and compare the result with the saved measurement.

```sh
python3 -B -m unittest discover -s surfing/trim
nice -n 10 python3 -B surfing/trim/run.py ss w0.95
cmp build/surfing/trim/full_ss_w0.95.json surfing/trim/traces/full_ss_w0.95.json
```

Use `--saved build/surfing/trim/full_ss_w0.95` on the simulation command to
remeasure an existing matching deck and trace. The defaults are TT 480 ps,
FF 304 ps and SS 2040 ps. Data ramps center 70, 40 and 120 ps after the
respective root rises. Replace the corner and width with a table entry to
reproduce that case. Rejected runs write their measurements and return status 1.
