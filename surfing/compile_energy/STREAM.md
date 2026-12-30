# Measure a compiled registered stream

Use [the registered exploration example](../../../wave-lab/examples/surf_block/STREAMING.md)
to build the four-product dot from RTL. The chosen
[graph](../compile_route/evidence/partition/dot4_wave.json) has 32 transmitters, each
driving two complementary pairs. Weak logic and the control network
occupy 10,482.55 µm². The clocked HD interface adds 2,068.23 µm² for
a total cell area of 12,550.79 µm². The [bench](../compile_io/README.md)
includes the data buffers, 32 launch latches, clock buffers, 10 capture
flops and 6 fF on every output. All draw from the measured rail. An
ideal source drives the root clock, clear and external data.

## Integrate the supply current

[The recorder](stream.py) rebuilds the bench and repeats the checks on
the original samples before keeping the pin events, report and compressed
VDD current. A failed run cannot contribute energy per result. Rechecking
the compact archive replays the local capture events, guarded reads,
launch constraints and current integration. Remeasuring every internal
pulse requires the original raw trace or another simulation.

Each burst has six useful launches and three extra clocks that hold
the final input. Burst pJ/result includes startup, all nine clocks
and the quiet tail. To match the [tile controls](../matched_power/README.md),
the occupied mean covers zero-based root intervals 3–5, or starts
later if the first capture needs more than three periods. The
changed-input mean excludes repeats. On the common
[training burst](../compile_dot/dot4_wave.hex), intervals 3 and 4
have new data and interval 5 repeats the previous word. Occupied mW
is 1,000 times the occupied pJ/cycle divided by period in ps.

A launch computes one dot. The comparison tile computes four dots
and shares its operand registers. Multiplying one-dot energy by four
would omit that sharing and the tile's different clock and wire loads.

## Reproduce the estimated-wire run

From `wave-physical` with [SKY130HD](../../route/README.md) set, run

```sh
g=surfing/compile_route/evidence/partition/dot4_wave.json
v=surfing/compile_dot/dot4_wave
work=$(mktemp -d)
nice -n 16 python3 -B -m surfing.compile_io "$g" "$v.hex" \
  --weak --auto --holdout "${v}_holdout.hex" --out "$work/run"
```

The [720 ps starting point](evidence/registered/estimated/trial-0/results.json)
passed the pulse checks. Flop 4 changed only once instead of three times.
The measured setup and hold constraints required a period of 891–1,171 ps
for a two-cycle capture and left no period for a three-cycle capture.
The [900 ps training run](evidence/registered/estimated/trial-1/results.json)
passed with a 450 ps high time, data arriving 180 ps before each root
and one guarded read 2,925 ps after launch. Its minimum launch slack
was 65.61 ps. The capture setup and hold margins were 18.84 and 271.18 ps.
At the five handoffs between useful words, at least 20 old arithmetic
gates remained high throughout the new launch. The last new transmitter
rose 54–131 ps before the last old receiver input, but 177–193 ps
after the first one.

The [selector](evidence/registered/estimated/schedule.json) froze that
setting before reading the six disjoint test words. Both bursts passed
all 60 output bits at the chosen read and at ±20 ps. The common Q band
was 2,342.5–3,062.5 ps on both bursts. The test had 61.27 ps of launch
slack and 18.84 ps of setup slack at the flops.

| Estimated wires, TT 1.8 V | Burst pJ/result | Occupied pJ/cycle | Changed pJ/cycle | Occupied mW |
| --- | ---: | ---: | ---: | ---: |
| [Training](evidence/registered/estimated/trial-1/power.json) | 72.85 | 48.88 | 49.92 | 54.31 |
| [Test](evidence/registered/estimated/holdout/power.json) | 73.86 | 50.60 | 50.60 | 56.22 |

## Audit a passing registered run

Point `trial` at a passing `surfing.compile_io` trial with its raw trace.
Add `--route PATH` to the recording command for a circuit with extracted
registered interconnect. Use a new destination path.

```sh
trial="$work/run/trial-1"
python3 -B -m surfing.compile_energy.stream "$g" "$work/archive" --record "$trial"
python3 -B -m surfing.compile_energy.stream "$g" "$work/archive"
python3 -B -m unittest surfing.compile_energy.test_stream
```

The tests check the arithmetic for the train and test sets and for
[the lower-right dot](evidence/registered/stress.hex) of the
[nine-word tile stress sequence](../power_tile/README.md).
