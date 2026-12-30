# Estimate energy per completed result

Compare a routed wave kernel and its two-stage reference at the same period.
Both must pass the timing and pulse checks, launch on every clock and
deliver the same 10,000 results two edges after launch. The estimate
covers the routed cells between and including the launch and capture banks,
the inserted delays and the local clock tree. See the [2×2 tile comparison](TILE.md)
for matched periods and separate fastest legal settings.

## Check the saved estimates

Run `python3 power/recount.py` from `wave-physical` with Python 3.10+.
The [saved results](results/) include the measured pin activity, routed
output capacitances and OpenSTA power tables. The script checks their
hashes, recalculates net switching from the transition counts and checks
the per-cell totals against the reported energy. It uses the stored
Liberty internal and leakage estimates. No EDA installation or build
directory is needed for this check.

At 3700 ps the [B1 dot product](results/b1/energy.json) uses an estimated
8.893 pJ per sum versus 9.154 pJ for `dot4cut_pipe`, a 2.85% reduction.
The 65 delay cells account for 1.365 pJ per sum. This comparison applies
only to B1. The faster carry-save layout has no overlap with the
registered cut's TT period range.

At 900 ps the [hd25cbm layout](results/hd25cbm/energy.json) uses an
estimated 3.047 pJ per four-count vector versus 3.508 pJ for
`small_hd_pipe`, a 13.13% reduction. The 12 delay cells account for
0.200 pJ per vector.

## Run the comparison

Run from `wave-physical` with `SKY130HD` set, OpenSTA on `PATH` and the
[routed trials](../../wave-lab/reports/arithmetic/README.md#replay-and-regenerate)
available.
For the [65-cell B1 repair](../../wave-lab/reports/arithmetic/plans/b1.json)
and the registered low-nibble cut, use one [gate case](../gate/README.md)
per invocation.

```sh
python3 gate/trial.py build/trials/cut/route/dot4cut_pipe power_cut tt:3700:2 --power
python3 gate/trial.py build/trials/b1/route/dot4_wave power_b1 tt:3700:2 --power
../wave-lab/scripts/cae.sh wave-gate power_cut
../wave-lab/scripts/cae.sh wave-gate power_b1
```

Pass the two directories printed after `Local results in` to the estimator,
registered reference first. Replace the example run names with your own.

```sh
python3 power/estimate.py build/vcs/run.PIPE build/vcs/run.WAVE
```

For the [four Hamming counts](../../wave-array/rtl/small_hd.sv), one result
is the entire eight-bit vector of four counts. Use these runs with the
same estimator.

```sh
python3 gate/trial.py build/trials/hd/route/small_hd_pipe power_hd tt:900:2 --power
python3 gate/trial.py build/trials/hd25cbm/route/small_hd_wave power_hd25cbm tt:900:2 --power
../wave-lab/scripts/cae.sh wave-gate power_hd
../wave-lab/scripts/cae.sh wave-gate power_hd25cbm
```

The estimator prints both energies and the path to `energy.json` under
`build/power/`. Each side has a power breakdown in `power.rpt`, per-cell
power in `instances.rpt`, net capacitances in farads in `caps.tsv` and
the VCS counters in `activity.txt`. These four files for each side and
the shared `energy.json` are enough for the offline check. Inspect
`coverage.rpt` for the full pin inventory. Run
`python3 -B -m unittest discover -s power` to check the activity parser
and trace alignment.

## What the estimate includes

* The VCS bench counts transitions and time high at every standard-cell
  pin, including local clocks and unconnected clock dummy outputs.
  `power.log` begins 0.95 periods plus 1 fs after capture of result 0.
  The following 9,996 periods cover results 1 through 9,996 while launches
  continue. The checker compares the input and Q transition counts to
  the driven words. It also integrates each receiver's separate D trace
  to check transitions and high time, including glitches.
* OpenSTA reads the routed Verilog, SPEF and Liberty for the selected
  corner. Both kernel examples use TT at 1.8 V and 25 °C.
  Each pin gets transitions per cycle and the fraction of time high.
  The source clock uses 50% duty and 100 ps input transition. Only the
  clock source and top-level output ports can lack explicit activity
  annotations. For every connected cell output, the script checks the
  reported switching watts against `0.5 × C × V² × transitions/second`.
  Clock buffer load sums the routed capacitances on the CTS buffer outputs.
* With one completed result per period, watts times period in ps gives
  pJ per result. Total power includes internal, switching and leakage power.
  The delay-cell figure is a subset of the total. The estimates depend on
  the digital SDF pulse model and Liberty power tables. They exclude
  external input drivers, added output loads, clock generation, stalls,
  calibration, tags and buffering outside the routed kernels.
