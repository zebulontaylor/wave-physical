# Local device mismatch on the folded dot

The [routed dot](../folded_rc/README.md) launches one four-product reduction every
680 ps at TT, 1.8 V and 25 °C. The [full test](run.py) keeps the nominal
root clock, 30 ps ramps, 70 ps data offset, area, coupled OpenRCX wires
and six words. It reads the ten receiver outputs at 1,960 ±20 ps after
each root rise. Every MOS in the transmitters, arithmetic, timing ladder,
assist tree and receivers gets its own fixed mismatch sample for the burst.

The nominal and mismatch runs delivered 0, 900, 123, 552, 471 and 471
at all three read times. They also passed the separate 1,950 ±20 ps read.
The 4,968 transistors occupy the same 387 cells and 10,978.0288 µm².
The mismatch run checks 16,696 model parameters and keeps all 7,775
coupling capacitors connected.

| Measurement | [Nominal](../folded_rc/evidence/routed_tt680.json) | [Seed 1](dot.json) |
| --- | ---: | ---: |
| Minimum assist peak, `f153` (V) | 1.66949 | 1.63924 |
| Minimum data peak, `n216` (V) | 1.65863 | 1.66091 |
| Worst data reset at gate 150 (V) | 0.06738 | 0.07235 |
| Minimum transmitter setup / hold (ps) | 107.095 / 158.133 | 106.744 / 145.160 |
| Common stored-output window (ps) | 1,832.5–2,042.5 | 1,842.5–2,047.5 |
| Supply energy per launch (pJ) | 70.122 | 69.773 |

The assist clears 1.62 V by only 19.24 mV with mismatch. The last
transmitter still rises at least 121.286 ps before any preceding result
reaches its receiver. The corresponding lead for the partial products is
0.538 ps, below the 5 ps simulation step. Supply energy includes startup
and drain but excludes the ideal sources driving data and clock.

Keep a separate read phase. Sampling exactly three periods after launch
works on seed 1 at 2,040 ps, but its late guard at 2,060 ps misses two
bits. The first is `q0` on launch 2.

## Clock duty at fixed launch rate

The [smaller test](slice.py) follows products 115, 118 and 121 into
majority gate 153 and three-input XOR 154. It retains 30 active cells
including the transmitter and timing paths, plus 41 load cells. The
[cut](../extracted/cone.py) grounds omitted inputs and places the full
coupling capacitance to ground on each net. This changes the electrical
environment. A failure in the cut need not occur in the coupled dot.

For the first three input words, the test checks 17 dual-rail outputs,
12 input pairs, 11 assist pins and three timing taps. It checks the six
transmitter inputs during their local launches. The XOR overlap is the
time all three selected inputs and the local assist stay above half
supply together. A negative value means their high intervals don't meet.

The two settings hold the root rises fixed and move each fall 30 ps later.
The [six pairs](slice.json) use the same 745 device samples on each
side of each comparison. Seeds 1 and 6 produced weak pulses on both
`f153` and `f154` with 50% duty. Both cleared 1.62 V at 54.4% duty.

| Across seeds 1–6 | 340 ps high, 340 ps low | 370 ps high, 310 ps low |
| --- | ---: | ---: |
| Passing bursts | 4 of 6 | 6 of 6 |
| Lowest timing peak (V) | 1.59749 | 1.62179 |
| Lowest data peak (V) | 1.83375 | 1.83342 |
| Highest data reset voltage (V) | 0.00479 | 0.00382 |
| Minimum input setup / hold (ps) | 115.329 / 162.814 | 115.764 / 162.604 |
| Minimum XOR overlap (ps) | 253.380 | 261.289 |

Seed 1 has the smallest margin at 54.4% duty. Repeating it with a 2 ps
maximum step in place of 5 ps gave 1.60100 V at 50% and 1.62179 V at
54.4%. The latter clears the limit by just 1.79 mV.

This change uses the same cells and period. The ideal clock generator
has to supply a shorter low phase. Longer high time doesn't help every
sample. For seed 3, the weakest peak fell by 2.63 mV and the final XOR
pulse rose 6.308 ps later. The full dot has only been tested here with
50% duty. Check its late taps, receivers and reset before applying the
clock change across the dot.

## Device model

The [pinned SKY130 cards](../models.sha256) contain commented Spectre
statistics blocks. In ngspice their mismatch multipliers default to zero.
The [sampler](models.py) asks ngspice which model bin it selects for each
polarity, length and width, then gives each transistor a separate copy of
that bin. It uses the PM3 expressions for `vth0`, `toxe`, `voff` and the
PMOS `nfactor`. The selected bin determines which coefficient from
`mismatch.corner.spice` to use. For example, a 0.55 × 0.15 µm NMOS in
bin 143 has a threshold scale of
`3.356 mV / sqrt(0.55 × 0.15)`, or 11.68 mV. Oxide thickness uses a
relative shift. The PMOS `voff` coefficients in the selected bins are zero.

Each multiplier is a unit normal draw keyed by seed, hierarchical MOS
name and parameter. A device shared by the cut and dot sees the same
sample. Seed 0 sets every multiplier to zero. Across all 79 signals
and 640 samples in the cut, the shared and per-device models with zero
mismatch agreed within 0.09 µV. The sampler treats separate
extracted fingers independently and requires a single finger and unit
multiplicity on each line. It checks ngspice's model parameter readback
against the bin expressions before accepting the waveform.

This tests the published equations under independent local draws. It
doesn't include spatial correlation, global process changes, power-grid
noise or clock jitter. The sample counts cannot establish yield.

## Reproduce

Run from `wave-physical` with Python 3.10+ for the offline evidence checks.

```sh
python3 -B -m unittest discover -s surfing/local_ocv
```

For new simulations use ngspice 45.2 with KLU, the
[pinned models](../README.md#reproduce) and the
[folded route](../folded_rc/README.md) in
`build/surfing/compact_route/dot4_folded`.

```sh
scratch=$(mktemp -d)
python3 -B surfing/local_ocv/run.py "$scratch/full" --seed 1
cmp surfing/local_ocv/dot.json "$scratch/full/dot/summary.json"
python3 -B surfing/local_ocv/slice.py "$scratch/cut" --seeds 6
cmp surfing/local_ocv/slice.json "$scratch/cut/summary.json"
```

Both commands retain the decks, logs, `readback.txt` and `trace.raw` in
the selected directories. The `probe/` directory holds the model bin
selection. Add `--measure-only` to recheck the saved traces. A failed
electrical check returns 1 after writing the summary. Expect that exit
code from `slice.py` for the two weak-pulse controls.
