# Regroup assist pins on a routed placement

Use the measured wire loads of a [compiled](../compile_route/README.md)
or [registered](../compile_io/ROUTING.md) circuit to choose new connections
between its final timing inverters and its gates. All cells, poses, ports,
branch inverters, data rails and clock levels stay fixed. The changed
connections need a new route, extraction and electrical test.

## Replay the RV32 plans

Start in `wave-physical` with the [SKY130HD environment](../../route/README.md),
Python 3.10+ and a C++17 compiler. The archive supplies the original placement,
training hash and SPEF. Each trial below uses the successful retry's recipe.

```sh
work=$(mktemp -d)
tar xJf surfing/compile_io/evidence/routes/rv32_exec.tar.xz -C "$work"
control="$work/rv32_exec"
graph=../wave-rv32/surfing/exec/graph.json
vectors=../wave-rv32/surfing/physical/train.hex
python3 -B -m surfing.compile_group "$graph" "$vectors" "$control" "$work/local" --guides --inputs-only
python3 -B -m surfing.compile_group "$graph" "$vectors" "$control" "$work/cross" --guides --cross-spines --inputs-only
python3 -B -m surfing.compile_group "$graph" "$vectors" "$control" "$work/cross" --guides --cross-spines --check
python3 -B -m surfing.compile_group.compare "$control" "$work/local" "$work/cross"
python3 -B -m unittest surfing.compile_group.test_group
```

Each `regroup.json` lists the entire alias assignment, per-leaf load estimates,
measured control loads and source hashes. `--check` regenerates the files
and compares their bytes. Add `--trace PATH` to the comparison to include
the [original TT760 transient](../../../wave-rv32/surfing/physical/README.md#what-changed-after-routing).
Use the simulation directory containing `trace.raw`, `run.sp` and `results.json`.
The comparison checks the control SPEF, physical graph, deck, sample hash,
root edges and pulse counts before measuring arrival differences.

For a physical trial use `--route` in place of `--inputs-only` with a fresh
output directory. The compiler uses the [shared routing lock](../compile_route/EXECUTE.md).
Keep the same control and options for `--check`. Supply new vectors with
`--check-hardware` to verify the trial's coupled extraction and reconnect
the same pulse assignment. The [registered bench](../compile_io/README.md)
loads the audited assignment with `--route PATH`. For a core-only run, call
`emit.layout(bind_route(d, path), route=path)` with `bind_route` from
`surfing.compile_group` and a fresh `emit.design` result.

## How the search chooses a move

The default permits exchanges within one tap. `--cross-spines` also permits
exchanges between taps at the same level. Each transmitter bank keeps its
fanout of at most four. A logic leaf can use one to eight slots. A gate can
move to a free slot or trade places with another gate. The [search](search.py)
visits up to eight neighboring leaves in horizontal order over four sweeps.

Each move must reduce a weighted sum of squared loads without increasing
the pair's total estimated wire capacitance, peak wire capacitance
or peak capacitance including gate proxies. The [wire model](../compile_rc/README.md)
uses placed pin centers. Each gate adds 3 fF and each transmitter 6 fF.
The weight is the measured-to-estimated wire load ratio clamped to 1–2.
An additional squared penalty applies to each moved pin whose new parent
branch has more measured capacitance above 20 fF than its old one. The
20 fF scale weights placement costs. Pulse height still needs a transistor test.

## Estimated leaf wire load

All values below are in fF before rerouting. The peak covers every active
leaf, excluding gate proxies. The two RV32 plans share the same control.

| Control | Pins moved | Peak before → after | Total before → after |
| --- | ---: | ---: | ---: |
| [Hamming](evidence/small_hd_wave_core.json) | 15 | 16.37 → 14.44 | 123.12 → 107.10 |
| [Registered Hamming](evidence/small_hd_wave_io.json) | 11 | 12.44 → 12.32 | 112.04 → 104.12 |
| [Adder](evidence/add8_wave_core.json) | 51 | 24.57 → 18.45 | 371.81 → 293.03 |
| [Registered adder](evidence/add8_wave_io.json) | 45 | 19.74 → 17.62 | 312.78 → 252.28 |
| [RV32, same tap](evidence/rv32.json) | 222 | 34.73 → 31.04 | 2347.52 → 2086.49 |
| [RV32, across spines](evidence/rv32.json) | 392 | 34.73 → 25.75 | 2347.52 → 1786.46 |

The original RV32 leaf `p2_10_l2` measured 92.87 fF against a 24.52 fF
estimate. The cross-spine plan reduces its pin span from 145.66 to 53.26 µm
and its estimate to 9.17 fF. The 90.64 fF parent wire `p1_13_b0` still has
the same terminals. It needs a placement or routing repair. Peak estimated
path resistance can also rise despite lower capacitance. On registered
Hamming it rose from 30.67 to 31.28 Ω.

On each of eight control launches, compare a moved pin's half-supply rise
with the median rise of the original pins on the destination leaf. The
95th percentile absolute difference was 64.61 ps in the same-tap plan.
For the 217 pins changing spines in the second plan it was 81.85 ps,
with a 119.79 ps maximum. For one moved pin the differences across the
destination's sinks and all launches spanned 29.84 ps. The maximum
simulation step was 5 ps. These differences quantify sensitivity to
choosing a different driver on the original layout. They cannot bound
arrival, pulse height or reset time after a reroute.
