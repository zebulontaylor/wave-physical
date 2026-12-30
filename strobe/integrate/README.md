# Route the datapath and programmable clock together

The [wave flow](../../../wave-lab/scripts/waveflow.py) runs this step for each
candidate layout. It takes a [physical trial](../../route/README.md) and its
nominal `programmable.json`, adds the [strobe](../README.md) to the mapped
netlist and creates a fresh layout. The top keeps its original ports and gains
an input `code[2:0]`. The two internal clocks drive separate launch and capture
trees. Clock-tree synthesis starts at the strobe outputs so it leaves the
selectable delay taps intact.

To reroute one candidate, run from `wave-physical` with the
[lab environment](../../../wave-lab/README.md#rebuild-the-arithmetic-experiment).
Set `stage` to a wave flow round directory and choose a new output directory.

```sh
stage=../wave-lab/build/waveflow_ID/binary_dot/round1
python3 -B -m strobe.integrate --trial "$stage/trial" \
  --programmable "$stage/programmable.json" --out build/joint_example
python3 -B -m strobe.integrate.drain build/joint_example/integrated.json
```

The first command checks the routed netlist against the integrated mapping,
extracts one SPEF and times all eight static codes at TT, FF and SS. Each
`route/<top>/<corner>/<code>/` holds the path and pulse reports, `clock.tsv`,
`raw.sdf`, `routed.sdf` and `timing.json`. Use the SDF only with its matching
code. OpenSTA disables paths for unselected mux inputs. The timing screen
checks register pulse widths, setup, next-wave hold, internal separation,
directional pulse cancellation and the gate bench's input drive. The nominal
search uses the requested uncertainty, period grid, jitter, drift and minimum
margin. To stress the same extraction, run the variation search below.

A completed search writes `integrated.json` even if no setting passes.
In `scenarios.<tag>`, compare `original` with `original_check` to see how
the standalone preset fared on the joint route. `point` is the fastest
passing setting, breaking ties by worst margin. Each code retains its
closest result. The timing checks include the propagated clock paths.
`phase_ps` summarizes the midpoint of the leaf skew range. Adding it to
the capture time again would count the strobe twice.

## Retune the extracted layout under local variation

Use the [lab environment](../../../wave-lab/README.md#rebuild-the-arithmetic-experiment)
with the GPURTL readers and matching SKY130 HD library. From `wave-physical`,
run the following on an existing joint route.

```sh
python3 -B -m strobe.integrate.variation build/joint_example/integrated.json \
  --ocv-ppm 50000 --margin-ps 25 --step-ps 10
python3 -B -m strobe.integrate.drain build/joint_example/integrated_ocv.json
```

The first command writes `integrated_ocv.json` beside the nominal table. It
exits 0 for a feasible sensor program, 1 for a rejected program and 2 for
invalid inputs. The Python function `strobe.integrate.variation.generate(path,
ocv_ppm=50000, margin_ps=25, step_ps=10)` returns the table without writing
it. Here `original_check` tests the nominal **joint** point under stress.
The new point must clear 25 ps on every datapath and clock check, including
each half-cycle pulse. Each corner still chooses its own period and code.

- The [data bounds](../../../wave-eda/variation/README.md#what-the-bound-covers)
  shorten early paths and lengthen late paths independently by 5%. They
  cover clock-to-Q, cells and wires, internal separation and directional
  cancellation. Signed register checks also require the data to be stable
  at the sampling edge.
- The selected launch and capture branches vary independently by 5% up to
  the strobe outputs. The residual differential skew budget is 20 ps.
  Two waves launched through the same branch share its delay. The gate
  bench's half-cycle drive also shares the launch branch. Input wires vary
  by 5%. Jitter and drift come from the nominal table.
- Clock pulse checks allow opposing shifts of 5% on the full rising and
  falling paths. Each selected clock arc must propagate its pending edge
  before the next input transition. The leaf checks also enforce the
  register's minimum high and low widths.
- The [sensor check](../../../wave-eda/calibration/README.md#reserve-margin-for-on-chip-variation)
  applies the same percentage to the effective tap arrivals before issuing
  presets. Gate simulation uses the nominal SDF at the selected settings.
  These bounds describe a delay stress model with one extracted RC network.

## Connect the controller

For a feasible two-cycle program, connect the same raw source clock to
`wave_strobe_presets.launch_clk` and the integrated top's `clk`. Connect
`strobe_code` to `code`. The strobe and both clock trees are already inside
the datapath. Keep the code stable throughout a burst and follow the
[park sequence](../README.md#change-the-code-between-bursts) between bursts.

The second command above reports timing at the top ports. For a word
accepted on source rising edge `n`, use the following strict bounds.

| Output field | Reference edge | Meaning |
| --- | --- | --- |
| `input_after_ps`, `input_before_ps` | `n` | The incoming word must reach the input ports between these offsets. A negative offset precedes the edge. |
| `sample_after_ps`, `sample_before_ps` | `n + capture_cycles` | Sample after the latest clock-to-Q and output wire delay, before the earliest update from the next word. |
| `drain_cycles` | `n` | Minimum whole source cycles before the last word has reached the unloaded output ports. |

Include producer delay, interconnect, additional load and receiver setup
and hold when checking a wrapper. A later drain indication does not extend
an individual word's sample window. The [integrated gate bench](../../gate/integrated.py)
checks a specific input drive half a period after the reference launch leaf,
with consecutive words tagged by launch index. Use the port bounds to check
a producer driven directly from the raw source.
For `integrated_ocv.json`, port timing includes the strobe shift and skew
relative to the raw source, the wire and clock-to-Q variation, and the
requested reserve at both ends of each input and sample window.

Run `python3 -B -m unittest strobe.integrate.test_integrate` for the offline
clock partition, timing and search tests.
