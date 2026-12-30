# Find branches vulnerable to pulse cancellation

A mapped output can meet its 20 ps stability guard while a delay cell downstream still has an output change pending. Use this optional diagnostic to pick pins for waveform inspection under VCS `+pulse_r/100 +pulse_e/100`.

From `wave-physical`, use a wave trial exported by [trial.py](../trial.py). The [SDF reader](../../../wave-eda/replay/routed.py) needs the GPURTL checkout and SKY130 HD Liberty directory. Set `GPURTL` and `SKY130HD` if they are outside the lab's usual locations.

```sh
python3 -B gate/inertial/quiet.py build/gate/hdall50 ss 3900 --directional
python3 -B gate/inertial/quiet.py build/gate/csa2 tt 3000 --directional --json
python3 -B -m unittest gate.inertial.test_quiet
```

The text report lists flagged branches or the tightest branch if none are flagged. JSON includes every combinational output and consumer, including capture D wires with no combinational delay to check. Warnings leave the exit status at zero. Invalid inputs stop the diagnostic.

## Read the margins

For each output, the [timing screen](../../../wave-eda/timing/README.md) gives a quiet interval of `T + early − late − uncertainty`. The diagnostic subtracts the difference between the slower and faster SDF wire delays, then compares the remaining interval to the largest maximum SDF delay from that input over all conditions and output transitions. The original guard slack appears separately in JSON.

For buffers and inverters, `--directional` uses the route's `internal.tsv` after checking that its rounded bounds reproduce `timing.json`. For a buffer, the two nominal thresholds are

```text
high pulse = late_rise − early_fall + wire_rise − wire_fall + cell_rise
low pulse  = late_fall − early_rise + wire_fall − wire_rise + cell_fall
```

The arrivals belong to the driver. An inverter swaps the two cell delays. A branch is flagged when the period minus uncertainty is at or below the larger threshold. For example, at SS and 3900 ps, the HDall50 branch from `_31_/X` to `wp_delay_0_0/A` allows 1295.356 ps for a low pulse after uncertainty. The falling delay is 1485.529 ps.

The comparison assumes the arrival bounds hold, the other inputs stay fixed and an opposite transition can cancel a pending output until its propagation delay elapses. Worst-case arrivals may require incompatible inputs. Multiple inputs changing together and glitches within one wave can also escape this check. Use timed traces to establish an actual cancellation. These estimates do not model analog pulse rejection or change the static timing window.
