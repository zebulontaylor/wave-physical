# Route a compiled block with input latches and capture registers

Follow the [placement and replay commands](PLACEMENT.md#route-and-replay)
from `wave-physical`. Set `top=small_hd_wave` for the Hamming block or
`top=add8_wave` for the adder. For the Weak or Tight arithmetic library,
add `--weak` or `--tight` to every invocation. The measurements below use
`--optimize --seed 37 --utilization .55 --attempts 3 --timeout 480`
with folded arithmetic.

## What the audit covers

The [placement generator](place.py) adds standard-cell rows around the
custom core. The global router can use met1 to reach these cells. Each
mixed layout receives its own detailed route and SPEF. `audit.json`
compares the recorded placement with both DEFs, resolves data and
clock pins against the coupled network, and reports area separately
for the generated cells and HD boundary. The clock load in the audit
ends at the primary clock pin. Include any upstream driver in the
electrical test that measures its slew and energy.

The [shared executor](../compile_route/EXECUTE.md) enforces the same
physical lock, time limits, DRC criteria and retry rules as the core.
`--spread` compares predicted routing demand before adding the HD
banks. Check `spread.json` for the decision and both estimates.
Use the same flag for `--check`. The `--check-hardware` mode reads
this choice from `recipe.json`.
`--edge-grid` requests 3.2 µm met4 and met5 power stripes extended to
the die edges. The audit checks the exposed ends and the 2×2 via4
arrays on both DEFs. The measurements below use the default 1.6 µm mesh.

| Circuit | Generated cells (µm²) | HD boundary (µm²) | All cells (µm²) | Row area (µm²) | Routed nets | Sink pins |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Hamming](evidence/routes/small_hd_wave.json) | 2,712.60 | 1,569.00 | 4,281.61 | 7,807.49 | 273 | 400 |
| [Add8](evidence/routes/add8_wave.json) | 5,512.79 | 1,172.37 | 6,685.16 | 12,276.77 | 485 | 766 |
| [RV32 ADD/SUB](evidence/routes/rv32_exec.json) | 35,806.84 | 4,560.62 | 40,367.47 | 85,439.44 | 3,074 | 4,908 |
| [RV32 carry increment](evidence/routes/rv32_increment.json) | 27,331.21 | 4,560.62 | 31,891.84 | 59,592.15 | 2,317 | 3,789 |
| [Weak TX2 dot](evidence/routes/dot4_tx2_weak.json) | 10,482.55 | 2,068.23 | 12,550.79 | 27,651.52 | 880 | 1,697 |
| [Four-symbol syndrome](evidence/routes/fec4_wave.json) | 5,615.39 | 2,531.18 | 8,146.56 | 14,834.23 | 541 | 833 |
| [FEC cube](evidence/routes/fec_pow3_wave.json) | 13,723.16 | 894.61 | 14,617.77 | 29,353.15 | 1,125 | 2,026 |

Both [Hamming](evidence/routes/small_hd_wave_execution.json) and
[Add8](evidence/routes/add8_wave_execution.json) closed on their first
placement. The mask checks for [Hamming](../assembly/compiled/small_hd_wave_reg.json)
and [Add8](../assembly/compiled/add8_wave_reg.json) distinguish
Euclidean spacing from the stricter square-corner checks. Check the
aperture, reset behavior and output words separately in the circuit
simulation.

## Verify a registered dot and its power rails

The [registered dot](evidence/routes/dot4_tx2_weak.tar.xz) uses the
[same lowered graph](../compile_route/evidence/partition/dot4_wave.json)
as the [held-input dot](../compile_route/EXECUTE.md#replay-a-routed-dot-with-spread-placement).
It substitutes the Weak cells and adds 32 launch latches, 10 capture
flops and their drivers. Both changes affect routing and timing.

The [original audit](../compile_route/evidence/executions/dot4_tx2_weak.json)
rejected the extracted block because all 21 VSS rails end 570 nm beyond
the final site. The last met4 stripe, centred at 159.39 µm, is 1.60 µm
wide. Its met1 via array needs metal out to 160.19 µm. The row ends at
159.62 µm and the die at 170 µm. The [rail check](../registered_route/audit.py)
now derives the landing size from the DEF cuts, spacing and enclosure.
Each uninterrupted rail must cover exactly the row and its complete
landings. The checker verifies the enclosing stripe and all three via
levels, rail clearance to the die and separation of the vertical supplies.

The [new audit](evidence/routes/dot4_tx2_weak_execution.json) preserves
the original failure records as `failed_execution.json` and
`failed_attempts.json`. Both DEFs and the extracted wires are unchanged.
To replay the package from `wave-physical`, run

```sh
work=$(mktemp -d)
graph=surfing/compile_route/evidence/partition/dot4_wave.json
tar -xJf surfing/compile_io/evidence/routes/dot4_tx2_weak.tar.xz -C "$work"
python3 -B -m surfing.compile_io.route "$graph" surfing/compile_dot/dot4_wave.hex \
    "$work/dot4_tx2_weak" --weak --optimize --spread --seed 38 \
    --utilization 0.47826086956521746 --guides --drt-iterations 32 --detour-limit-ff 50 --check
python3 -B -m surfing.compile_io.route "$graph" surfing/compile_dot/dot4_wave_holdout.hex \
    "$work/dot4_tx2_weak" --weak --check-hardware
```

For a failed audit after a complete extraction, use
`python3 -B -m surfing.compile_io.reaudit SOURCE GRAPH NEW_PARENT/NAME --weak`.
`NAME` must equal the source directory name. The command requires a
recorded attempt history. It reproduces the checks in a separate directory
and publishes the copy only if the circuit, placement, parasitics and new
audit all match. A failed route or incomplete extraction requires a fresh run.

## Route the FEC kernels

From `wave-physical`, replay the [four-symbol route](evidence/routes/fec4_wave.tar.xz)
with the archived training and holdout vectors. The second check verifies
the pin connections for the new values. It does not simulate the circuit.

```sh
work=$(mktemp -d)
name=fec4_wave
d=surfing/fec/$name
tar -xJf "surfing/compile_io/evidence/routes/$name.tar.xz" -C "$work"
python3 -B -m surfing.compile_io.route "$d/graph.json" "$d/train.hex" "$work/$name" \
    --weak --optimize --spread --seed 37 --guides --drt-iterations 32 --detour-limit-ff 50 --check
python3 -B -m surfing.compile_io.route "$d/graph.json" "$d/holdout.hex" "$work/$name" \
    --weak --check-hardware
```

Set `name=fec_pow3_wave` to repeat the checks on the
[cube](evidence/routes/fec_pow3_wave.tar.xz). It passed the 50 fF
[global screen](evidence/routes/fec_pow3_wave_screen.json) with a
49.51 fF estimated peak on the timing leaves. The peak reached
58.33 fF after extraction. The screen can reject long detours early,
but it cannot guarantee electrical margins.

For a new run, give the first Python command a fresh output directory and
replace `--check` with `--attempts 3 --stagnation 10 --timeout 1800`.

## Replay the processor arithmetic block

The [RV32 block](../../../wave-rv32/surfing/physical/README.md) includes
the input latches, clock and data buffers, the dual-rail
arithmetic and the output flops. Its first global route had 135 units of
overflow. The [automatic second attempt](../compile_route/evidence/executions/rv32_exec.json)
raised the row budget by 15% and selected seed 38. The [router](evidence/routes/rv32_exec_execution.json)
finished with zero overflow and zero detailed-route markers. This is
an OpenROAD check. The assembled masks revealed a met2 hole between a
pin and a route. OpenROAD sees the cell geometry through LEF abstracts.
The archive preserves the routed metal before any mask correction.

To check the exact [archived metal and SPEF](evidence/routes/rv32_exec.tar.xz)
from `wave-physical`, unpack the route into an empty directory. Keep
the `rv32_exec` basename so the annotation matches the original report.

```sh
work=$(mktemp -d)
tar xJf surfing/compile_io/evidence/routes/rv32_exec.tar.xz -C "$work"
graph=../wave-rv32/surfing/exec/graph.json
stim=../wave-rv32/surfing/physical
python3 -B -m surfing.compile_io.route "$graph" "$stim/train.hex" "$work/rv32_exec" --optimize --seed 37 --check
python3 -B -m surfing.compile_io.route "$graph" "$stim/cpu.hex" "$work/rv32_exec" --check-hardware
```

The first check reconstructs the layout and verifies both attempts.
The second binds the independent processor vectors to the same wires.
Neither check runs a circuit simulation. To repeat physical synthesis
with the same recovery budget, use a fresh output path.

```sh
python3 -B -m surfing.compile_io.route "$graph" "$stim/train.hex" "$work/fresh/rv32_exec" \
    --optimize --seed 37 --attempts 3 --stagnation 10 --timeout 1800
```

### Find heavily loaded internal wires

Use the same command on an input plan or a completed layout. The
[wire report](pressure.py) ranks the largest estimated and measured
loads separately. For a routed plan it verifies the audit, then counts
planar guide edges on each layer. Grid lengths exclude vias and pin
access and may differ from detailed wire lengths.

```sh
python3 -B -m surfing.compile_io.pressure "$work/rv32_exec" --limit 4
```

The [largest extracted loads](evidence/routes/rv32_exec_pressure.json)
show why a placement estimate alone can miss a pulse failure. The
global guides already detour well beyond the estimated connection lengths.

| Wire | Estimated length (µm) | Guide length (µm) | Estimated load (fF) | Extracted load (fF) |
| --- | ---: | ---: | ---: | ---: |
| Data `t940` | 42.86 | 351.90 | 9.46 | 52.05 |
| Branch `p1_13_b0` | 104.72 | 545.10 | 18.47 | 90.64 |
| Leaf `p2_10_l2` | 162.94 | 593.40 | 24.52 | 92.87 |

### Compare placement feedback and guide changes

`--guides` reads the spare track counts after global routing. It
considers internal data and timing trees with met2 terminal access.
The [guide policy](../compile_route/mixed_guides.py) can replace
lower-layer detours with met2–5 tracks. It leaves the HD pin routes
alone and gives no capacity credit for released met1 tracks. Use the
same placement seed and utilization to isolate the effect of routing.

```sh
python3 -B -m surfing.compile_io.route "$graph" "$stim/train.hex" "$work/rv32_guides" \
    --optimize --seed 38 --utilization 0.47826086956521746 --guides --stagnation 10
```

The [guide-only run](evidence/routes/rv32_guides.json) kept the original
placement and initial global guides byte-for-byte. Three timing leaves
had shorter legal trees. OpenROAD [cleared the last two shorts](evidence/routes/rv32_guides_execution.json)
in iteration 20. The [paired measurements](evidence/routes/rv32_guides_paired.json)
show why a clean route still needs electrical checks.

| Wire | Original (fF) | Guide pass (fF) |
| --- | ---: | ---: |
| Leaf `p2_10_l2` | 92.87 | 37.54 |
| New peak leaf `p0_9_l1` | 56.10 | 48.78 |
| Branch `p1_13_b0` | 90.64 | 96.95 |
| Data `t940` | 52.05 | 54.34 |

The guide pass found no eligible replacement for the last two wires.
Both loads rose during detailed routing. To compare existing results
without repeating the route, unpack the [guided layout](evidence/routes/rv32_guides.tar.xz)
in the same directory as `rv32_exec` using
`tar xJf surfing/compile_io/evidence/routes/rv32_guides.tar.xz -C "$work"`.

`--partition` compares a second placement using the data-flow graph.
To use measured wire loads, supply `--wire-control "$work/rv32_exec"`
on a fresh build with the original placement options and a single
attempt. Each retry changes the seed and target density. The compiler
rejects mismatched masters, poses or connectivity. It keeps a snapshot
in `wire_control.json`, which `--check-hardware` reuses when reading
new vectors. This feedback can move cells. Compare it separately
from a guide-only change.

Compare extracted loads with the original layout. The command verifies
both routes and requires matching cells, connectivity, floorplan and
technology. It pairs the heaviest nets of each class from both layouts
so a new maximum stays visible even when the original long wire shrinks.

```sh
python3 -B -m surfing.compile_io.pressure "$work/rv32_guides" \
    --control "$work/rv32_exec" --limit 2
```

Each `delta_ff` is the trial load minus the original load in fF.
The report also gives the mean, 95th percentile and maximum across
all nets of that class. The `--limit` argument only affects the
number of individual nets listed from each route.

To regenerate the measured feedback placement, use the exact inputs
of the successful second attempt. The [detour report](../compile_route/EXECUTE.md#feed-measured-detours-into-another-placement)
exports all verified loads even when only the largest examples
are printed.

```sh
python3 -B -m surfing.compile_route.detours "$work/rv32_exec" \
    --write-control "$work/rv32_loads.json" > "$work/rv32_detours.json"
python3 -B -m surfing.compile_io.route "$graph" "$stim/train.hex" "$work/rv32_feedback" \
    --optimize --seed 38 --utilization 0.47826086956521746 --guides \
    --wire-control "$work/rv32_loads.json" --inputs-only
cmp "$work/rv32_feedback/preflight.json" surfing/compile_route/evidence/partition/rv32_plan.json
```

The [original route](evidence/routes/rv32_exec_detours.json) has
55 qualifying wires. Its highest priorities in the three classes are
`t940`, `p1_13_b0` and `p2_10_l2`. The [guide-only route](evidence/routes/rv32_guides_detours.json)
has 59, despite the drop in peak leaf load. Use a fresh directory
and omit `--inputs-only` to measure the effect of moving cells.

The [feedback layout](evidence/routes/rv32_feedback.tar.xz) passed
[route and SPEF checks](evidence/routes/rv32_feedback.json).
It [shortened all three original detours](evidence/routes/rv32_feedback_paired.json)
but [created new ones](evidence/routes/rv32_feedback_pressure.json).
For example, `t940` fell from 52.05 to 3.98 fF while `n743` rose
from 5.69 to 104.94 fF. The [new report](evidence/routes/rv32_feedback_detours.json)
flags 72 wires, so the lower load on the chosen wires did not improve
the worst case. Check the [global guide screen](../compile_route/EXECUTE.md#screen-the-global-guides)
before spending another detailed route on a similar placement.

### Compare parasitics after filling a metal hole

The [mask checker](../assembly/holes.py) found a 305 × 370 nm void
in met2 and generated a rectangular fill. The [repair manifest](../assembly/compiled/rv32_exec_filled_repairs.json)
records both DEF hashes, the anchor, hole and overlap. To repeat only
the electrical comparison, apply the saved [generated DEF difference](evidence/routes/rv32_exec_filled.patch)
to a separate file. Use the unpacked `work` directory above.

```sh
mkdir "$work/filled"
cp surfing/assembly/compiled/rv32_exec_filled_repairs.json "$work/filled/repairs.json"
patch -s -o "$work/filled/routed.def" "$work/rv32_exec/routed.def" \
    < surfing/compile_io/evidence/routes/rv32_exec_filled.patch
python3 -B -m surfing.compile_route.reextract "$work/rv32_exec" "$work/filled" "$work/comparison"
```

The comparison holds the physical lock while it imports the original
and revised DEF in separate OpenROAD sessions. It verifies the same
rectangle difference after writing out both databases. It checks all
loaded signal pins, capacitances and resistance paths against the
compiled netlist. The two imports isolate the effect of the rectangle
from any change caused by reading DEF back into the extractor.

The [paired extraction](evidence/routes/rv32_exec_rcx.json) retained
the met2 fill in DEF. The two SPEFs differ only in their date fields.
All 3,074 net capacitances and 4,908 driver-to-sink resistances matched.
For example, `n1040` has 3.53008 fF in both runs. OpenRCX therefore
reports no change from this fill. The model gives no bound on the
physical change in capacitance.

The [corrected masks](../assembly/compiled/rv32_exec_filled.json) pass
the KLayout checks and [Euclidean Magic](../assembly/compiled/rv32_exec_filled_access.json).
Magic's square-distance rules still flag 5,224 regions, including
additional checks at HD pin accesses. The correction only fills the
met2 hole. It does not shorten the three high-load routes above.

## Reproduce the smaller RV32 candidate

The compiler's [carry-increment mapping](evidence/increment/mapping.json)
keeps 65 launch latches and 32 output flops. It reduces the logic
depth from 15 to 13 and the physical cell count from 1,864 to
1,450. The [first placement](evidence/increment/preflight.json) uses
31,891.84 µm² of cells in 59,592.15 µm² of rows. Its [pressure
report](evidence/increment/spread.json) estimates routing demand before
adding the boundary. To reproduce this placement from `wave-physical`,
use the exact [training vectors](evidence/increment/training.hex)
from compiler selection.

```sh
candidate=surfing/compile_io/evidence/increment
python3 -B -m surfing.compile_io.route "$candidate/rv32_surf_operation.json" \
    "$candidate/training.hex" build/surfing/compile_io/increment_plan \
    --optimize --spread --seed 37 --inputs-only
cmp "$candidate/preflight.json" build/surfing/compile_io/increment_plan/preflight.json
```

The [completed route](../compile_route/evidence/executions/rv32_increment.json)
used that first placement. The guide pass ran before detailed routing
with no detour veto. To check the [saved layout](evidence/routes/rv32_increment.tar.xz)
and its measured loads, run from `wave-physical` with `candidate` as above.

```sh
replay=$(mktemp -d)
tar xJf surfing/compile_io/evidence/routes/rv32_increment.tar.xz -C "$replay"
python3 -B -m surfing.compile_io.route "$candidate/rv32_surf_operation.json" \
    "$candidate/training.hex" "$replay/rv32_increment" --optimize --spread \
    --seed 37 --guides --drt-iterations 32 --check
python3 -B -m surfing.compile_route.guide_screen "$replay/rv32_increment" \
    --limit-ff 50 --compare
```

The [guide prediction](evidence/increment/guide_prediction.json) used
the 50 fF screen selected on the larger circuit. It was saved before
SPEF extraction. The [measured comparison](evidence/routes/rv32_increment_screen.json)
confirmed all three predictions and found a fourth over-limit timing leaf.
No data rail or timing branch exceeded 50 fF. The largest
[measured loads](evidence/routes/rv32_increment_pressure.json) were
27.67 fF for data and 35.02 fF for a branch.

| Timing leaf | Guide prediction (fF) | Extracted (fF) |
| --- | ---: | ---: |
| `p2_5_l1` | 87.47 | 83.10 |
| `p2_5_l0` | 77.34 | 70.99 |
| `p0_6_l1` | 55.08 | 51.31 |
| `p2_6_l0` | Below threshold | 54.27 |

## Plan a registered 2×2 tile from RTL

Run from `wave-eda`. The compiler can duplicate the launch pairs that
feed both products of a shared operand. It can place an output receiver
up to two logical levels early. The arithmetic proof checks the settled
word. It cannot establish that the early outputs overlap in time.

```sh
out=../wave-physical/build/surfing/compile_tx2/tile_lead2
python3 -B -m surfing.lower frontend/tiled.json ../wave-array/rtl/dot4.sv \
    ../wave-array/rtl/tiled.sv --mapper auto --scheduler auto --duplicate \
    --capture-lead 2 --out "$out"
python3 -B -m surfing.vectors "$out/tiled_wave.json" --out "$out/train.hex"
python3 -B -m surfing.vectors "$out/tiled_wave.json" --out "$out/test.hex" --holdout "$out/train.hex"
```

The [selected graph](evidence/tiled/tiled_wave.json) drives 128
two-pair transmitters from 64 latches. Four timing chains serve 968
logic cells. The 40 outputs each have a receiver and capture flop.
Use the archived inputs from `wave-physical` to repeat the placement.

```sh
d=surfing/compile_io/evidence/tiled
p=build/surfing/compile_io/tile_plan
python3 -B -m surfing.compile_io.route "$d/tiled_wave.json" "$d/train.hex" "$p" \
    --inputs-only --optimize --spread --partition --seed 38 --utilization 0.47826086956521746
cmp "$d/preflight.json" "$p/preflight.json"
python3 -B -m surfing.compile_io.pressure "$p" | cmp "$d/pressure.json" -
```

The [plan](evidence/tiled/preflight.json) places 1,850 cells occupying
48,666.68 µm² in 104,680.40 µm² of rows. The [partition pass](evidence/tiled/partition.json)
reduced peak local demand from 26.23 to 25.55. The [estimated loads](evidence/tiled/pressure.json)
still reach 46.55 fF on the largest timing leaf. These figures describe
placement only. They exclude detailed-route detours.
