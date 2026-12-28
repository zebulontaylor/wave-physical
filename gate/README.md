# Check which launch reaches the parity register

Run the [parity routing flow](../route/README.md) through the routed screen
first. From `wave-physical`, keep `SKY130HD` set to the same Liberty directory
and use the sibling `wave-lab` checkout to run VCS on CAE.

```sh
python3 gate/export.py
../wave-lab/scripts/cae.sh wave-physical
```

The exporter writes `build/gate/{tt,ff,ss}.sdf`. The CAE helper prints the
local log directory under `build/vcs/`. Look for four `PASS parity_gate_tb`
lines in `summary.log`. VCS compiles one binary per corner and runs each
period separately.

| Cell corner | Period (ps) | Launch sampled on capture edge i |
| --- | ---: | --- |
| TT | 900 | i − 2 |
| FF | 570 | i − 2 |
| SS | 3576 | i − 2 |
| TT | 2000 | i − 1 |

The slow TT clock is a negative control for two-cycle capture. The next
word reaches the receiver before the intended capture edge. Each case must
match its expected launch for all 10,000 words and disagree with the other
latency at least once. The different periods test separate operating points.
They do not establish a common clock period across corners.

## How the test works

The stream starts at zero, flips one more bit per clock through all 64 bits,
then uses a deterministic xorshift sequence. The bench counts rising edges
on the routed capture flop (`_126_/CLK`), so clock insertion does not offset
the word index. It drives the next input half a period after each edge and
checks the launch bank and result three quarters of a period after the edge.
Both checks run after clock-to-Q delay. A different mapping must preserve
the `data_q` bus and capture instance references or update the bench.

The [exporter](export.py) checks the routed input hashes and reuses the
[screen constraints](../scripts/measure.tcl). Each XOR and XNOR input has
two Liberty arcs. A temporary Liberty copy tags them with `sdf_cond` so VCS
selects the correct arc for the other input's value. The resulting endpoint
timing must match the original `paths.tsv`. Delays stop at capture Q.
The exporter omits the short wire from Q to the top-level output because VCS
applies that wire's delay to Q itself. Check `compile_<corner>.log` for
SDF warnings. The `TFIPC` warnings on `clkload*` are expected for open dummy
outputs.
The corner logs give the measured clock insertion and capture-to-result delay.
The bench rejects clock insertion and capture delays near the 1 ps defaults
in the [cell models](cells.v).

## Read the receiver trace

The helper passes `+trace=<corner>_<period>_events.log` to record receiver
events for each case. For example, `tt_900_events.log` contains the two-cycle
TT trace. Times are integer femtoseconds from the start of the simulation.

| Record | Meaning |
| --- | --- |
| `D <time> <bit>` | A change at `_126_/D`, including warmup and glitches |
| `C <time> <index> <bit>` | Rising edge at `_126_/CLK` with a valid capture. The bit gives the expected parity of the data word launched at the zero-based index. |
| `E <time>` | End of observation, three quarters of a period after the last capture |

After log transfer, the [pin checker](../../wave-lab/scripts/verify_trace.py) compares
the D transitions with the expected bit, clock spacing and per-transition setup
and hold budgets. It writes `pin_checks.json` next to the logs and exits nonzero
on a missing launch, incorrect value, incomplete trace or timing violation.
The bench separately checks the actual result after clock-to-Q delay.

## Model limits

This is a propagation experiment. It uses the maximum SDF delay per arc
with one extracted interconnect model across the three corners. It omits
setup, hold and pulse-width checks. The small digital cell models cannot
predict metastability or analog pulse rejection. Use the static timing
screen to check margins. Matching this stream does not establish signoff.
