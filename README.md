# Screen a wave-pipelined region

Compare two implementations of the same logic with one input launch per clock.
The `*_pipe` baseline registers the midpoint. The `*_wave` candidate removes
that register bank and keeps the launch and capture flops. The timing screen
asks whether the receiver can safely capture an older launch.

| Design | RTL in sibling checkouts | Launch bits | Midpoint bits in baseline | Capture bits |
| --- | --- | ---: | ---: | ---: |
| `dot4` | [Four 4-bit products and their sum](../wave-array/rtl/dot4.sv) | 32 | 32 | 10 |
| `sll` | [RV32 logical left shift](../wave-rv32/rtl/sll.sv) | 37 | 34 | 32 |
| `parity` | [64-bit XOR tree](../wave-array/rtl/parity.sv) | 64 | 8 | 1 |

## Map and time the designs

Run from `wave-physical` with Python 3.8+, Yosys with ABC and OpenSTA
(`sta`) on `PATH`. The scripts use Yosys 0.59+110 and OpenSTA 2.7.0 command
interfaces. Point `SKY130HD` at the directory containing these Liberty files.

```text
sky130_fd_sc_hd__tt_025C_1v80.lib
sky130_fd_sc_hd__ff_n40C_1v95.lib
sky130_fd_sc_hd__ss_n40C_1v40.lib
```

```sh
export SKY130HD=/path/to/OpenROAD/test/sky130hd
python3 scripts/screen.py --guard-ps 20
python3 scripts/screen.py --design parity --guard-ps 20
```

The first screen runs `dot4` and `sll`. Use `--design` to run
one pair. Each top gets a separate `build/<top>/` directory. Yosys maps once
at TT, then OpenSTA reads the same netlist at all three cell corners.
Both shifters use `dfxtp_2` for the shift amount flops that drive mux banks,
including the baseline's two upper shift bits at the midpoint.

The mapped estimate uses pin capacitance, ideal clocks with a 100 ps transition
and no routed wire delays. For propagated clocks and extracted interconnect,
follow the [routing guide](route/README.md). Keep `--guard-ps 20` on the
`--routed` screen to include internal checks. Results go to
`build/route/<top>/`. The script verifies the mapped netlist hash, rejects
partial SPEF annotation and permits missing annotation only on disconnected
clock-tree dummy outputs. All cell corners share one SPEF per routed top.

## Check the clock period

From this directory, use the [period solver](../wave-eda/timing/README.md)
with one cycle per baseline stage and two cycles across the wave region.

```sh
python3 ../wave-eda/timing/window.py build/dot4_pipe/timing.json --cycles 1
python3 ../wave-eda/timing/window.py build/dot4_wave/timing.json --cycles 2
```

Exit code 1 means the proposed timing fails. If `min_period_ps` exceeds
`max_period_ps`, no period satisfies every supplied corner at that capture
phase. To check routed timing, use `build/route/<top>/timing.json` instead.
After screening all three pairs with internal checks, run
`python3 ../wave-lab/scripts/compare.py` to compare the candidates at each
corner and across corners. Add `--routed` for extracted results.

The default `--uncertainty-ps 20` and example `--guard-ps 20` are exploratory
margins. The solver charges the uncertainty once per check. Omitting
`--guard-ps` limits the screen to register endpoints.

## Read the timing evidence

* `summary.json` gives the physical D pin count, input hashes, TT mapped
  cell area in µm² and per-corner arrival ranges. Even for a routed screen,
  this area excludes clock-tree and layout additions. A flagged slew or
  capacitance violation needs investigation in `<corner>/limits.rpt` before
  relying on the timing numbers.
* `<corner>/paths.tsv` records the worst-slack register path for each D pin,
  data transition and check. The baseline includes intermediate and output D
  pins. Primary I/O paths are outside the region. The script checks all four
  paths per pin against the mapped flop inventory, OpenSTA's pin arrivals
  and reported slacks. The 10 ns clock in `critical.rpt` supplies a reference
  for those checks. The solver computes the period independently.
* `timing.json` has separate `:rise` and `:fall` rows per D pin. Each keeps
  the early arrival with its signed hold requirement and the late arrival
  with its setup requirement. Arrival includes launch clock latency,
  clock-to-Q and the data path, minus capture clock latency. The exporter
  rounds early down and late, setup and hold up to integer picoseconds.
* With a guard, the wave screen checks every mapped combinational output.
  The earliest transition of the next wave can differ in polarity from the
  latest transition of the current wave, so each output uses the earliest
  and latest arrival across both polarities. `<corner>/internal.tsv` lists
  raw cell output arrivals in ns, ordered min rise, min fall, max rise,
  max fall. Only mapped combinational outputs enter the solver.

This static screen does not test pulse propagation, functional sensitization,
local variation or a physical phase generator. A feasible interval is a
candidate for further verification. Run `python3 -m unittest discover -s scripts`
to check the conversion and coverage rules without EDA tools.

Use the [timed parity diagnostic](gate/README.md) to check which launch the routed receiver samples. Run the [lab comparison](../wave-lab/README.md) to view both variants at the same launch rate.
