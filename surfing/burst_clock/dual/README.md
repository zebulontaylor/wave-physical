# Start the shared adder clock one nanosecond after issue

Use [`burst()`](__init__.py) with [`control.drive(True)`](../control.py)
for a 5,500 or 5,300 ps CPU period. At 5,200 ps use `burst(short_tail())`
to clear the selector sooner. Both presets supply five 760 ps pulses
at `ctrl_clk` with 380 ps high and switch `select` about 20 ps after the
first pulse. The [input contract](../README.md#connect-the-generator)
still applies apart from the CPU period and output loads.

The [fixture](../control.py) presents 82.12 fF for the estimated adder
clock, 121.408 fF for 32 extra capture pins and wires, and 12 fF for
select. Replace `Cmacro`, `Cbank` and `Csel_out` when connecting their
actual loads. The 52 cells including drivers occupy 409.1424 µm²
before placement. The shunts account for 221.36 fF internally or
206.36 fF with the shorter tail. Their physical area and attainable
precision remain unknown.

## Measured TT behavior

The [measurements](results.json) use two consecutive acceptances with
request set 400 ps before the first CPU edge and held through the second.
The 5,500 ps and short 5,200 ps cases add an idle slot. Energy per
acceptance includes that idle slot when present and covers only the
generator, drivers and their loads. The ideal CPU sources and arithmetic
consume no power in this fixture.

| Case | First pulse (ps) | Select low by (ps) | Rearm slack (ps) | pJ per burst |
| --- | ---: | ---: | ---: | ---: |
| cpu5500 | 993.013–993.789 | 5,212.842 | 267.158 | 10.808 |
| cpu5300 | 993.001–993.789 | 5,212.842 | 67.158 | 10.782 |
| cpu5200 | 993.010–993.789 | 5,212.843 | −32.843 | 10.782 |
| short5200 | 993.004–993.789 | 5,076.075 | 103.925 | 10.760 |

Rearm slack measures the time remaining after select falls through
10% of supply, less a 20 ps guard. The internal active-low clear can
span the next CPU edge. Even at `short5200` it returns above 90% of
supply 507.439 ps before the next set drops below 90%. Keeping
request valid only from −350 to +100 ps leaves 97.752 ps of guarded
selector rearm, 31 ps of enable setup and 158 ps of hold in that preset.

The four rows have pulse periods of 759.875–760.067 ps. The [checker](check.py)
requires complete pulses at 10%, 50% and 90% of supply and ±6 ps
for period, high and low times, and select delay. The earliest launch
test assumes data settles by 577 ps and needs a further 255 ps lead.
This leaves at least 161 ps at the four nominal settings. Arithmetic,
data selection, capture and downstream clock distribution need their
own timing checks.

## Fit and replay

The [fitter](tune.py) replaces the three initial delay cells with one
`clkbuf_4` and starts from the [later direct setting](../direct_fit.json).
It corrects the leading phase with a 3.3 ps/fF gain and reuses the
[half-period fit](../fit.py) for the rest. After four [measured steps](fit.json)
the largest nominal error is 0.133 ps at the −350/+100 ps request.
The 2 ps simulation step and 0.01 fF update grid limit the interpretation
of that residual. The short preset quarters the final four shunts and
rounds up to whole fF. They affect the selector clear path after pulse five.

With the short setting rounded to 0.25 fF, a further ±1% common trim
shift gives periods of 757.231–762.880 ps and at least 91.035 ps rearm
slack. The 5,500 ps fit fails the period test at ±5% common trim.
Those checks leave fixed loads and transistor parameters unchanged.

From `wave-physical`, use the [ngspice setup](../../README.md#reproduce).
The live command writes `fit.json`, `results.json` and raw traces.
The replay command checks the decks and remeasures each trace.
The offline test uses the checked-in JSON alone.

```sh
work=$(mktemp -d)
nice -n 15 python3 -B -m surfing.burst_clock.dual.check "$work"
python3 -B -m surfing.burst_clock.dual.check "$work" --replay
python3 -B -m unittest surfing.burst_clock.dual.test_dual
```
