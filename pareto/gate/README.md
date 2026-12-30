# Check the launch index on a routed tile

Run one 64-bit input word per rising edge. Each word encodes two rows and two
columns of four unsigned 4-bit values. Its four dot products occupy 40 output
bits. With an expected delay of K cycles, launch n must appear at the local
receiver edge n + K. Every run uses the same 10,000-word stream unless a
directed substitution is listed.

The [comparison](../../../wave-lab/reports/pareto/README.md) joins the results
here with the [static timing sweep](../../../wave-eda/variation/pareto/README.md).
All VCS runs use a fixed source period and the selected corner's propagation
delays. Even when the sweep chose a period under ±5% path variation, VCS
uses the original corner SDF. A passing burst establishes the sampled
arithmetic and pin timing for that stream. Use the static bounds for the
shortest supported period with source error or path variation.

## Selected measurements

Each linked result includes the layout hash, period, expected index, clock
reference, SDF coverage, local receiver times and hashes of the raw logs.
Periods are in ps. Three periods in one row refer to TT, FF and SS in that order.

| Layout | K | Period | What the check establishes |
| --- | ---: | --- | --- |
| [tile_k3d](results/pareto_k3d.json) | 3 | TT 1591, 1592, 1593 | All three integer periods in the guarded nominal TT window pass. |
| [tile_k3d](results/pareto_k3d_at2.json) | 2 | 2500 / 1600 / 10400 | The nominal gate runs pass at each period selected by the ±5% static screen. |
| [tile_k3b](results/pareto_k3b.json) | 3 | TT 1819, FF 1153 | Both lower limits pass. The file also includes shorter probes without the source guard. |
| [tile_k4](results/pareto_k4_at3.json) | 3 | 2300 / 1500 / 9000 | One physical layout accepts three cycles at all three nominal corners. |
| [tile_k3phase](results/pareto_k3phase.json) | 3 | TT 1345, 1350 | Routed delayed capture clock, input drive referenced to launch bit 0. Both pass this burst outside the static window. |
| [tile_k3phase](results/pareto_k3phase_at2.json) | 2 | 2100 / 1300 / 8800 | The same routed clocks pass at the nominal two-cycle grid settings. |
| [tile_k3h](results/pareto_k3h.json) | 3 | TT 1433 | No intentional clock shift. The burst passes outside the static window. |
| [pipe2d](results/pareto_pipe2d_floor.json) | 2 | TT 2385 | At the guarded nominal limit, all 840,000 midpoint samples pass. The smallest observed midpoint setup margin is 8.451 ps. |
| [pipe6](results/pareto_pipe6_floor.json) | 6 | TT 1379 | All 6,920,000 midpoint samples pass at the guarded clock pulse limit. |
| [pipe8](results/pareto_pipe8_edge.json) | 8 | TT 1360, 1345 | Seven midpoint banks checked. The 1345 ps point misses the guarded clock pulse limit at 50% duty. |
| [hybrid3b](results/pareto_hybrid3b.json) | 3 | TT 1690 | Four registers at age one and twenty at age two. The narrow nominal window closes under the source guard. |
| [tile_k4](results/pareto_k4_near.json) | 4 | TT 1690, 1693 | Both bursts pass outside the static four-cycle window. |

The layout identifier records the design target. The case's
`expected_latency` sets the checked K. The saved `windows` field describes the
original route target. Recompute the interval when changing K.
At TT 1591 on `tile_k3d`, the last of the third word's 64 launch Q changes
precedes the earliest first capture by 1071.876 ps. The netlist contains
only the 64 launch and 40 capture registers. Thus three words entered the
same combinational network before the first word was sampled.

## Reproduce a run

From `wave-physical`, follow the [gate setup](../../gate/README.md) for the
SKY130 libraries and OpenSTA. Supply a completed compact tile under
`build/trials/NAME`. If `build/gate/NAME/manifest.json` already exists, reuse
that export and start with the second command. Choose a fresh regression name.

```sh
python3 -B pareto/gate/preflight.py tile_k3d
python3 -B pareto/gate/prepare_depth.py tile_k3d check_three tt:1591 tt:1592 tt:1593
../wave-lab/scripts/cae.sh wave-pareto check_three
```

The launcher prints a local directory under `build/vcs`. Pass its
`run.XXXXXXXX` basename to `python3 -B pareto/gate/archive.py run.XXXXXXXX`
to recheck the raw files and write `results/check_three.json`. It rejects
changes to an existing measurement. With no arguments it checks the compact
records offline. Run the checker tests with
`python3 -B -m unittest discover -s pareto/gate`.

Use `--expect 3` on `tile_k4` for the three-cycle configuration. For
`tile_k3phase`, use `--drive-launch` so the data drive follows launch bit 0
by half a period. The default drive follows capture bit 0 by half a period.
Both use actual leaf clock rising edges. An intentional routed clock offset
is present in the original SDF and needs no `--phase-ps`.

## What gets checked

- Preflight checks the netlist, parasitic and library hashes and preserves
  the raw SDF. A negative connected cell delay excludes that corner. For
  example, `pipe5` has a TT measurement and no FF gate claim.
- The bench checks launch D and Q, samples every result Q at 90% of a period
  after its own capture edge, and records all receiver D transitions. The
  postprocessor reconstructs rising clock insertion from the SDF in fs,
  regenerates the stimulus and arithmetic, and checks both polarities of
  setup and hold with 20 ps uncertainty. The earliest capture0 fixtures
  conservatively round odd periods down by 1 ps for the input margin alone.
- The first 16 words alternate zeros and ones. Every launch bit must visibly
  switch during the first K launches. For registered cuts, every midpoint
  has a defined age, 10,000 D-to-Q samples, and live setup and hold monitors.
  Comparing the standard outputs to the adjacent launch at K − 1 disagrees
  9,921 times in 9,999 comparisons. A separate [wrong-index control](results/pareto_k3_wrong.json)
  requests K = 2 on the original three-cycle layout and fails at launch 0.
- Cases use the [gate propagation model](../../gate/README.md). Source clock
  pulse width, receiver aperture, and cancellation of narrow data pulses
  are separate checks. Clock or data loss can stop a run before 10,000
  samples. Failed cases preserve the first bad launch and the CAE exit code.

## Why a passing burst can miss an error

Shortening `pipe2d` to [TT 2361](pipe2d_2361.json) trips the `m1_80/D`
monitor on edge 168, checking launch 167. This period is 16 ps below
the static setup floor before source error. The monitor checks setup
and unknown D together, so the log supplies neither a measured negative
slack nor an arithmetic verdict for that word. VCS exits with code 3.

At [TT 2028](results/pareto_probe_2028.json) on `tile_k3`, launch 1931
needs output bit 5 high. The high pulse on `wp_delay_99_0/A` lasts
604.353 ps, 1.543 ps short of the annotated 605.896 ps rise delay.
No rise reaches X. At [TT 2030](results/pareto_probe_2030.json), the
same pulse survives by 0.457 ps. Both periods fail the conservative
pulse screen. Use `--probe wp_delay_99_0/A --probe wp_delay_99_0/X` to
record the two traces.

For a separate phase experiment, `--phase-ps` adds delay to the capture
clock leaf wires when positive and to launch clock leaf wires when negative.
Only a copy of the SDF changes. The original SDF hash and requested
shift stay in the record. Large added wire delays can filter clock pulses
under the simulator's inertial model. At TT 1336 on `tile_k3d`, the
50% duty [clock controls](clock_controls.json) at K = 3 with +683 ps
and K = 4 with −653 ps recorded no receiver samples and no launch Q changes,
respectively. Neither yielded a usable arithmetic
test. With 742 ps high and 594 ps low, the second configuration delivered
all clock edges. The drive phase remains half the period after launch bit 0.

```sh
python3 -B pareto/gate/prepare_depth.py tile_k3d check_pair tt:1336 \
  --expect 4 --phase-ps -653 --drive-launch --high-ps 742 \
  --prefix ../wave-eda/replay/adversarial/k3d.hex
../wave-lab/scripts/cae.sh wave-pareto check_pair
```

The [standard burst](results/pareto_clock1336.json) passes. Replacing
launches 16 and 17 with the [directed pair](../../../wave-eda/replay/adversarial/k3d.hex)
makes [bit 35 fall 3.236 ps before capture](results/pareto_directed1336.json).
The command intentionally exits with code 3. This counterexample rules out
the synthetic setting even on the nominal SDF model.
