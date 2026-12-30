# Run a generated block in an isolated directory

Use the [compiler route command](README.md) from `wave-physical`. Supply a
fresh output path per run. The directory can be outside the checkout. Each
attempt writes its own LEFs, placed netlist, pulse deck, floorplan, route
script, logs, DEFs, parasitics and pin checks. `--inputs-only` regenerates
the physical inputs without using OpenROAD. `--check` rebuilds them in a
temporary directory and compares the route audit with the measured files.

```sh
d=../wave-eda/build/surf_lower
trial=build/surfing/compile_route/example
python3 -B -m surfing.compile_route "$d/add8_wave.json" "$d/add8_wave.hex" "$trial" \
    --optimize --seed 37 --guides --attempts 3 --timeout 1800 --lock-timeout 3600
python3 -B -m surfing.compile_route "$d/add8_wave.json" "$d/add8_wave.hex" "$trial" \
    --optimize --seed 37 --guides --check
```

## Queue and limits

[The executor](execute.py) takes an exclusive lock on
`wave-physical/build/route.lock` even if the output path is elsewhere.
Invoke the CLI directly. An outer lock on the same file would prevent
the executor from acquiring it. The child process inherits the lock.
Every run uses two OpenROAD threads, explicit cell locations and
the router's default disabled net-order randomization. The placement
seed controls the optional optimizer. Reusing a seed fixes the search
inputs, but a different tool build or thread schedule can change a route.

The two limits apply separately to each attempt. `--lock-timeout` bounds
time waiting for the physical slot. `--timeout` bounds OpenROAD and
its Tcl helpers. A timeout stops their process group and preserves the
last completed reports. These limits exclude placement preparation,
output validation and any separate circuit simulation.

`--drt-iterations N` bounds the detailed router's own iteration schedule
to 1–64. Omit the option to use the router's default. Pass the same value
to `--check`. Set this bound when a diagnostic DEF is useful. If the
solver returns with violations, the script writes `routed.def` and
stops before extracting parasitics. An earlier wall timeout or
stagnation stop interrupts the solver and can leave only `placed.def`
and per-pass reports.

`--stagnation N` stops the solver if the same nonempty DRC reports
persist for N completed passes. Choose N ≥ 3. The default, 0, disables
this check. A repeated count alone leaves the solver running. Each
marker must match in rule, layer, coordinates and affected nets.
The check uses completed reports in order even if the solver skips
iteration numbers.
When the attempt budget allows it, this failure starts a new placement.
The router may still be able to finish after this point. The
[folded dot](../compact_route/folded/dot4_folded.json) closed after
six consecutive passes reported an identical short. A limit of five
would have stopped that run. Leave the check disabled to give the
router its full time allowance.

## Diagnose a run

Monitor one or more active directories without taking the route lock.

```sh
python3 -B -m surfing.compile_route.execution_report \
    build/surfing/compile_route example --progress
```

The command follows the current attempt, reports the last solver
stage and shows the active solver deadline in UTC. It counts only
completed DRC passes. If a nonempty marker report is available,
`hotspots` groups its violations by rule, terminal type and 20 µm
square. Coordinates denote the lower-left corner of each square.
The command sets
`verified` to false because this is a live observation. Use
`--check` on the route command to verify the finished layout.

`execution.json` records the phase, queue and solver times in seconds,
exit status, error messages and per-layer global congestion. It also
reports detailed-routing violation counts by pass, the latest available
marker counts and the largest memory sample printed by the router.
If the solver stops mid-pass, the marker file can correspond to an
earlier completed pass. Use `openroad.log` to see the last progress event.

A successful attempt advances from `running` to `extracted` and finally
`passed`. The executor checks the input hashes before and after routing,
rejects global overflow, requires zero DRC markers and verifies cell
placements in both DEFs. Extraction checks compare every loaded net's
driver and sink pins, capacitance sums and resistance connectivity against
the physical graph. The final check reconstructs the distributed SPICE
deck and binds the verified `audit.json` to `execution.json`.

With more than one attempt, the [recovery policy](recovery.py) retries
a placement that cannot fit, a pin-access failure, global track overflow
or an incomplete detailed route. It increases the area budget and advances
the placement seed. A missing library, timeout, changed netlist or failed
extraction ends the run. Inspect `attempts.json` and the per-attempt
subdirectories for failures. A retry changes the physical experiment, so
use a single attempt when isolating the effect of a placement or guide policy.

For runs with an attempt budget greater than one, use `--trace` to check
the recipe, saved inputs, phase and router metrics on every attempt.
The command accepts either a routed design or a terminal failure. An
incomplete run fails this check. For example, after the
[registered examples](../compile_io/ROUTING.md) run

```sh
python3 -B -m surfing.compile_route.execution_report \
    build/surfing/compile_io small_hd_wave add8_wave --trace
```

For attempts with residual markers, `hotspots` summarizes terminal
classes and rule counts. The ten busiest 20 µm squares are sorted by
marker count. A marker belongs to the square containing its lower-left
corner. This helps distinguish a crowded channel from isolated pin
access issues even if the global router reported no overflow.

### Feed measured detours into another placement

After a successful run, `python3 -B -m surfing.compile_route.detours "$trial"`
checks the SPEF against the recorded loads. It ranks data, branch and
leaf nets using the [placement objective](PARTITION.md). This command
supports both the generated core and a core with HD boundary registers.
A net qualifies when its measured capacitance exceeds the highest
estimate in its class and exceeds 1.35 times its own estimate. Both
reference values have a 1 fF floor. `eligible` counts all qualifying
nets. `--limit` changes how many examples to print in each class.

To save every load for replay, pass `--write-control NEW_FILE`. Use
that file with `--wire-control` on the original graph, cell library
and placement recipe. The snapshot binds the placement, wire terminals
and measurements. Use the seed and utilization of the successful attempt,
which can differ from the initial values. See the [registered
example](../compile_io/ROUTING.md#compare-placement-feedback-and-guide-changes)
for an end-to-end replay. The report identifies large detours. It
doesn't validate the pulse waveform or decide when a sample is safe.

### Choose a guide repair policy

Both the held and registered compilers use the original global guides by
default. Choose at most one policy before detailed routing.

* `--guides` shortens eligible detours using available tracks.
* `--ripup` lets the [solver](ripup.py) reroute competing wires together
  when a track is occupied. Each proposed group must fit the available
  tracks and reduce predicted load without creating a new family peak.
* `--ripup-batch` uses [joint path selection](ripup_batch.py) to compare
  alternatives across several groups at once. This option needs SciPy
  for the route and its replay.
* The held compiler also accepts `--guide-control PATH` to select
  detours using the extracted loads of a prior route with the same placement.

These policies save the original `route.guide`, the proposed `repaired.guide`,
the router's `imported.guide` and the decisions in `repairs.json`. Repeat
the option with `--check` to regenerate the proposal and verify the imported
guide boxes. Detailed routing and extraction can change the order of
candidates by load. Use the extracted capacitances for comparisons.

### Screen the global guides

Add `--detour-limit-ff 50` to the route command to check the last
global guides before detailed routing. Both compiler entry points
leave this check off by default. When guide repair is active, the
[screen](guide_screen.py) reads the imported, repaired guides.
It writes `detour_screen.json` and requests another placement if any
predicted wire exceeds both the selected fF limit and the two relative
thresholds used for measured wires. Use `--attempts` to set the
total budget. On the last attempt a rejection leaves a failed
run without a detailed route. Keep the same limit for `--check`.

To assess the policy on completed layouts without invoking OpenROAD,
run this command from `wave-physical` on an [unpacked RV32 route](../compile_io/ROUTING.md#replay-the-processor-arithmetic-block).

```sh
python3 -B -m surfing.compile_route.guide_screen "$work/rv32_exec" --limit-ff 50 --compare
```

The estimator counts each planar grid edge once. It multiplies that
length by the layer capacitance, using met2 as a proxy for lower
layers. It omits vias and within-grid wiring. The grid can hide
short jogs and the detailed router can change a path. The comparison
applies the same three thresholds to extracted capacitances.

| RV32 placement and guides | Predicted | Measured | Common |
| --- | ---: | ---: | ---: |
| [Original](../compile_io/evidence/routes/rv32_exec_screen.json) | 8 | 7 | 6 |
| [Shortened guides](../compile_io/evidence/routes/rv32_guides_screen.json) | 6 | 5 | 5 |
| [Measured feedback](../compile_io/evidence/routes/rv32_feedback_screen.json) | 7 | 11 | 7 |

The 50 fF example was chosen with knowledge of these three runs.
Treat it as a routing budget. A pulse driver can fail at lower loads,
so keep the coupled simulation and captured-word checks. On a
[different arithmetic mapping](../compile_io/ROUTING.md#reproduce-the-smaller-rv32-candidate),
the same policy identified three of four over-limit wires with no
false alarms.

### Review large dot products

The [automatic dot trial](evidence/executions/dot4_wave.json) shows
both limits. Four units of global overflow on seed 37 triggered a
larger core. Seed 38 eliminated global overflow. Its last completed
detailed pass still had 163 markers when the 600-second limit expired,
so the run stopped without a SPEF. To reproduce the same budget with
the archived graph and burst, use

```sh
python3 -B -m surfing.compile_route surfing/compile_dot/automatic.json \
    surfing/compile_dot/dot4_wave.hex build/surfing/compile_route/dot4_wave \
    --optimize --seed 37 --attempts 3 --timeout 600
```

The [duplicated transmitter trial](evidence/executions/dot4_tx2_lead2.json)
used 387 cells occupying 10,978.03 µm². It allowed receivers to finish
up to two logic levels early. The last completed detailed pass had
nine shorts and one spacing violation when the 1,800-second limit
expired. Seven markers fell in one 20 µm square. This placement has
no verified parasitics. To regenerate the graph, run from `wave-eda`.

```sh
python3 -B -m surfing.lower frontend/dot4.json ../wave-array/rtl/dot4.sv \
    --mapper auto --scheduler auto --duplicate --capture-lead 2 \
    --out ../wave-physical/build/surfing/compile_tx2/lead2
```

From `wave-physical`, run the same placement and routing policy.

```sh
python3 -B -m surfing.compile_route build/surfing/compile_tx2/lead2/dot4_wave.json \
    surfing/compile_dot/dot4_wave.hex build/surfing/compile_route/dot4_tx2_lead2 \
    --optimize --seed 37 --attempts 3 --stagnation 10 --timeout 1800
```

The time limit applies to each solver invocation. The number of passes
completed in that interval depends on the host.

### Replay a routed dot with spread placement

The [same 387-cell graph](evidence/partition/dot4_wave.json) routed
with a lower density target, a new seed, spread placement and guide
repair. The [first attempt](evidence/executions/dot4_tx2_spread.json)
reached zero detailed-route violations in 532 seconds. This run
changed several inputs together, so it cannot isolate the benefit of
any one option.

The [audit](evidence/routes/dot4_tx2_spread.json) covers 754 signal
nets and 1,529 sinks on 23,402.44 µm² of custom rows. It assumes
held inputs and excludes an external register bank. The
[global screen](evidence/routes/dot4_tx2_spread_screen.json) passed
every guide at 50 fF. The extracted peak leaf load reached 50.65 fF,
up from the 38.92 fF guide estimate. Check the extracted circuit
separately before selecting a launch interval.

Use the [saved route](evidence/routes/dot4_tx2_spread.tar.xz)
from `wave-physical` to verify the placement, route records and
holdout connections without rerunning OpenROAD.

```sh
work=$(mktemp -d)
graph=surfing/compile_route/evidence/partition/dot4_wave.json
train=surfing/compile_dot/dot4_wave.hex
tar -xJf surfing/compile_route/evidence/routes/dot4_tx2_spread.tar.xz -C "$work"
python3 -B -m surfing.compile_route "$graph" "$train" "$work/dot4_tx2_spread" \
    --optimize --spread --seed 38 --utilization 0.47826086956521746 \
    --guides --drt-iterations 32 --detour-limit-ff 50 --check
python3 -B -m surfing.compile_route "$graph" surfing/compile_dot/dot4_wave_holdout.hex \
    "$work/dot4_tx2_spread" --check-hardware
```

To run the physical solver again, use the first Python command with
a fresh output directory and replace `--check` with
`--attempts 3 --stagnation 10 --timeout 1200`.

## Compare placement and guide policies

Use one base directory per design and three siblings with suffixes
`_place`, `_guides` and `_both`. Enable `--optimize`, `--guides` or both
respectively. After checking each run, compare them with

```sh
python3 -B -m surfing.compile_route.execution_report \
    build/surfing/compile_route small_hd_wave add8_wave
```

The report checks identical netlist, floorplan, library, routing reserve
and technology inputs. Each pair with the same placement must have identical
placement commands. Each pair with the same guide policy must have identical
route scripts. `detailed_route_seconds` is the final detailed-router timer
in the log. `openroad_seconds` covers the entire physical invocation.
The original reference launches used the same scripts and shared lock,
but only the router's timer is available on those runs.

The [eight recorded trials](execution_evidence.json) all reached zero
router violations. Wire length covers all routed signal nets. Peak
capacitance uses the largest extracted load on any internal data rail.

| Policy | Hamming wire (µm) | Hamming peak (fF) | Add8 wire (µm) | Add8 peak (fF) |
| --- | ---: | ---: | ---: | ---: |
| Baseline | 3,285.69 | 7.46 | 8,464.82 | 15.57 |
| Placement | 3,368.09 | 12.01 | 8,350.86 | 16.87 |
| Guides | 3,285.35 | 7.42 | 8,516.08 | 18.08 |
| Both | 3,356.88 | 12.08 | 8,311.36 | 19.66 |

On Add8 the combined policy shortened total wire by 1.8% while
increasing the largest data load by 26%. A placement score alone
cannot establish that the final circuit supports a shorter period.
Check the routed loads and pulse timing before selecting the layout.
