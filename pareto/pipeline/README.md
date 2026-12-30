# Choose register cuts for the compact tile

A tile launched at edge `n` returns all four 10-bit sums at `n + K`.
Every rising edge accepts new rows and columns. The [stage report](stages.json)
lists the width of each register bank from the 64 shared launch bits to
the 40 result bits. At each cell corner, the minimum period is the larger
of the worst single-stage setup bound and the clock pulse bound. Every
stage also needs nonnegative hold slack.

## How the cuts work

[The scheduler](cuts.py) works on the gates of one mapped
[`dot4compact_wave`](../../../wave-array/rtl/dot4compact.sv). It keeps
partial products at the launch end and applies the same cut to all four
copies. For a proposed stage budget, a gate cannot precede any of its
inputs. If a chain of gates exceeds the budget, its last gate must be
at least one stage later than its first. Earliest legal stages in
topological order give a feasibility test for the period search.

For each net the number of required flops is the stage of the last
consumer minus the stage of the driver. One shift chain supplies all
consumers at their required ages. The scheduler minimizes the sum of
these differences at the smallest modeled budget, or at a larger
budget selected with `--extra-ps`. The linear program uses only
differences and integer bounds. It checks that the solution is integral.

The estimates use fixed gate delays and 720 ps for launch clock-to-Q,
410 ps for later clock-to-Q and 120 ps for the capture check. They guide
placement of the cuts. Resizing the launch flops preserves the schedule,
so the estimates stay the same. Use the [extracted paths](../route/README.md)
to compare actual periods and areas.

## Reproduce the maps

Work in `wave-physical` with Python 3.10+, SciPy (1.15.3 for these cuts),
Yosys and the [SKY130 environment](../../route/README.md). If the
`compact1` kernel is missing, generate it once using the isolated trial
driver. The mapper checks the kernel netlist, RTL and library hashes.

```sh
python3 -B scripts/trial.py --name compact1 --top dot4compact_wave \
  --rtl ../wave-array/rtl/dot4compact.sv --bits 32 10 0
```

Use an unused directory for each map. `build.py 3` writes to
`build/trials/pipe3/tiledcompact_pipe` by default. The same command takes
depths 4, 5, 6 and 8. The [routing guide](../route/README.md) covers
routing and paired drive-strength trials. Two cuts trade a larger
estimated delay budget for fewer flops.

```sh
python3 -B pareto/pipeline/build.py 2 --extra-ps 110 --launch-drive 2 \
  --out build/trials/pipe2d/tiledcompact_pipe
python3 -B pareto/pipeline/build.py 3 --extra-ps 165 \
  --out build/trials/pipe3a/tiledcompact_pipe
```

The three-cycle allowance reduces the first internal bank from 200 to
140 bits and the second from 68 to 60. The two-cycle cut registers 21
bits per dot. The earlier `compact_cut15` registers 15 per dot using
the [original adder boundaries](../../scripts/compact_cut.py).

## Check arithmetic and alignment

The [mapper](build.py) reads the emitted Verilog back with the same
Liberty cell models. It checks each clock, propagates the launch age of
every data bit and rejects gates combining different ages. A Yosys SAT
miter compares the complete output against the [tile RTL](../../../wave-array/rtl/tiledcompact.sv)
delayed by `K − 1` clocks. Counting the launch as edge 1 puts capture at
edge `K + 1`. All initial register values and all input words are free.
The fixed ages and absence of feedback let the same proof apply to any
consecutive launches. The generated folder retains `proof.ys`, `proof.log`
and the schedule in `tile_map.json`.

After routing, [stages.py](stages.py) checks that bypassing the inserted
flops recovers every original pin connection. It groups the extracted
setup and hold checks by destination bank and writes
`build/pareto/stages.json`. The unit tests compare the archived stage
limits with the routed path reports and exercise mixed-age inputs,
incorrect operands and missing timing checks.

```sh
python3 -B pareto/pipeline/stages.py compact_cut15 pipe2d pipe3 pipe3a
python3 -B -m unittest discover -s pareto/pipeline
```
