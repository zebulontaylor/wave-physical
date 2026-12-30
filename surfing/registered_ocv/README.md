# Check an automatically clocked registered circuit under local variation

Use a passing TT [registered search](../compile_io/README.md) with coupled
signal wires and a disjoint holdout. The checker rejects estimated
interconnect, missing holdouts and changed or rejected settings before
running a device probe. It replays both the selected training burst and
the holdout's measured clock and data pins. All variation runs keep the
same holdout inputs, physical route, launch period, data phase, duty,
capture edge, drain clocks and output read.

## Run the checks

From `wave-physical`, give the command a completed registered directory
with `schedule.json`, `frozen.json` and the trial and holdout reports.
For example, the following paths select the Ethernet FEC4 circuit once
its coupled holdout has qualified.

```sh
base=surfing/fec/measurements/coupled4
graph=surfing/fec/fec4_wave/graph.json
route=build/surfing/compile_io/fec4_wave
work=$(mktemp -d /dev/shm/registered-ocv.XXXXXX)
nice -n 16 python3 -B -m surfing.registered_ocv "$base" "$work" --graph "$graph" --route "$route"
```

The command returns 0 if every case passes, 1 for an electrical or
timing failure, and 2 for an invalid input or simulator error.
A failed variation case stays in `summary.json`. A rejected nominal
point gets no variation runs. The [graph](../fec/fec4_wave/graph.json)
and expected words must match the holdout. For another circuit, change
all three source paths together and use a fresh work directory.

The [registered variation runner](../compile_ocv/README.md#replay-a-registered-interface)
applies one fixed per-device mismatch draw (`mm1`) and two opposing
25 mV threshold shifts (`d25`, `t25`). It probes the pinned transistor
bins and checks the parameter readbacks in ngspice. The shifts separate
data and timing devices by 50 mV and reverse direction in the second
case. These are TT sensitivity measurements. They do not establish
yield, global FF or SS behavior or a worst-case delay.

## Inspect a result

The [pin replay](./__init__.py) checks guarded setup, hold, clock widths,
rail counts and amplitude, output words at the fixed read and ±20 ps,
and the input reserve used during the [phase search](../compile_io/schedule.py).
The reported `pre_ps` and `post_ps` take the smaller margin at the launch
latch or transmitter on each side of the pulse. Both must cover at least
two simulation steps. This reserve can reject a case whose output words
all match. `electrical` records the underlying electrical verdict while
`passed` includes the reserve.

Keep `summary.json` and `pins/` together for offline replay. Rechecking
the device readbacks requires the original simulation directory.

```sh
python3 -B -m surfing.registered_ocv "$base" "$work"
nice -n 16 python3 -B -m surfing.registered_ocv "$base" "$work" --graph "$graph" --route "$route" --measure-only
python3 -B -m unittest discover -s surfing/registered_ocv
```

The offline tests replay the [registered Hamming control](../compile_ocv/registered.json).
Seed 1 passes. All 64 useful bits also match under both threshold
shifts, but the data shift leaves 9.130 ps of lead and the timing
shift leaves 6.113 ps of trail against the required 10 ps. The tests
also reject changed schedules, route identities, repeated device
measurements and substituted pin events.
