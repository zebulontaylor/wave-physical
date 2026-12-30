# Check delayed events and pulse cancellation

Run these commands from `wave-physical`. The first tests the trace checker
locally. The second runs [the bench](replay_tb.sv) on CAE and checks both
returned logs in the printed `build/vcs/run.*/` directory.

```sh
python3 -B -m unittest discover -s gate -p test_fixtures.py
../wave-lab/scripts/cae.sh wave-fixtures
```

Look for `PASS replay_tb` and a passing transition and capture check for each
case. Both files use the [receiver trace format](../README.md#read-the-receiver-trace)
with absolute times in fs. Inputs start at zero. The first `D` record marks
the output settling from X to zero.

* For `pulse_events.log`, the bench drives the [pulse stimulus](../../../wave-eda/replay/pulse.vcd)
  through a continuous assignment with a 2 ps delay. The rise at 65 ps is still
  pending at the 66 ps replay boundary. The fall there cancels it. Only the
  rise at 68 ps reaches D, at 70 ps. Samples at 64 and 128 ps expect 0 and 1.
* For `delay_events.log`, the bench launches one bit of `101101` every 64 ps
  starting at 192 ps.
  Three 45 ps stages pass each change. Capture starts at 336 ps, two
  periods plus 16 ps after launch. Launches 2 and 3 both drive 1, so the
  receiver must report two captures without an intervening D transition.

Use both logs to check [continuous replay](../../../wave-eda/replay/README.md).
These cases test digital inertial delay. The [routed parity bench](../README.md)
checks SDF propagation separately.
