# Check a delay repair

[check.py](check.py) proves that two flat SKY130 HD netlists agree at every
register D and CLK pin and primary output. With a repair plan it also checks
which sink received each delay chain. Moving a buffer to the wrong branch of a
shared net can preserve the logic while changing the timing of both branches.

From `wave-physical`, set `SKY130HD` as in the [mapping guide](../README.md)
and put Yosys on `PATH`. For example, check an existing routed control and run
the tests with the actual TT library. The RTL mutation test also needs the
unedited `csa1` trial and skips when its mapped netlist is absent.

```sh
python3 equiv/check.py --top dot4_wave --routed \
  build/dot4_wave/mapped.v build/route/dot4_wave/routed.v
python3 -B -m unittest discover -s equiv
```

For a [trial](../scripts/trial.py) with a plan, replace `b1` with its build
name. The first command checks the applied edits. The second checks that
routing preserved those edits.

```sh
trial=build/trials/b1
d=$trial/dot4_wave
python3 equiv/check.py --top dot4_wave --plan "$d/plan.json" \
  "$d/base.v" "$d/mapped.v"
python3 equiv/check.py --top dot4_wave --routed \
  "$d/mapped.v" "$trial/route/dot4_wave/routed.v"
```

Success prints JSON with `equivalent: true`, input hashes and register and
output bit counts. A failed check exits nonzero. A SAT counterexample names
the mismatched pins or ports. A wiring error identifies the first differing
cell or driver. Use `--liberty PATH` to select another corner's cell functions.

## What the checks cover

Yosys reads the Liberty functions and verifies that each `dfxtp` model uses
a positive-edge flip-flop. The proof pairs registers by instance name,
supplies the same arbitrary Q values and primary inputs to both circuits,
and asks whether any D, CLK or output bit can differ. This compares the
zero-delay state transitions for all two-state inputs and initial states.
It requires matching register identities, so it cannot compare a retimed
design with the original.

* `--plan` checks the original Verilog hash and reconstructs the expected
  driver of every sink, including each `wp_delay_<edit>_<stage>` cell and
  the unedited loads of a shared net. It also checks cell types after resizing.
  Edits run in order. Each `sink` and the pins in its `also` list must share
  one driver at that step. For example, a two-cell segment feeding `g/A`
  and `h/B`, followed by one cell on `h/B`, leaves `g/A` on the second
  stage and connects `h/B` to the third. An incorrect tap fails the wiring
  check even when the SAT proof succeeds.
* `--routed` checks the same wiring with allowances for clock buffers, dummy
  clock loads and antenna diodes. Combine it with `--plan` to compare the
  original `base.v` directly with `routed.v`.
* For a trial with deliberate launch skew, pass the same
  `--launch-clock-stages N` with `--routed`. The checker traces each clock
  back to its original driver. Every register fed by a primary input must
  see `wp_launch_delay_0` through `wp_launch_delay_<N-1>` in order. All
  other registers must bypass those stages. Ordinary CTS buffers can appear
  anywhere along the path.

## Compare a new mapping with the RTL

The [tile mapper](../scripts/tile_map.py) invokes [prove_tile](tile.py)
before applying delay edits. It compares the mapped dot products with the
portable SystemVerilog using arbitrary operands and initial state. The
register names can differ. The first two rising edges load the input and
output banks. Yosys checks all result bits after the second edge. The
registered `tiledcompact_pipe` comparison adds one output register to the
reference in the proof and checks after the third edge. The checker
separately verifies that the mapped registers use `clk` directly.
The tile mapper saves the proof and hashes of its inputs in `tile_map.json`.

Use the [timing screen](../README.md) and [timed simulation](../gate/README.md)
to check delay, pulse behavior and the launch captured at a physical edge.
