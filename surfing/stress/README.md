# Local threshold shifts in a pulsed adder

At 550 ps between launches, raising the evaluation NMOS thresholds by
25 mV delayed outputs of the [two-bit adder](../arithmetic/add2.py) by
up to **18.78 ps without assistance and 4.57 ps with it**. The timing
path matters too. When the same data perturbation coincided with a
25 mV decrease in the timing inverter threshold magnitudes, assisted
outputs arrived up to 16.42 ps early.

## What changes in the circuit

The adder has a half adder, seven banks of four dual-rail relays, then
two levels that finish the upper sum and align the outputs. In assisted
runs, one clock drives a [transistor chain](../pulses/chain.py) with ten
loaded taps. The control ties every gate's `fast` input low and omits the
chain. Both versions use 1 fF of extra load per internal rail and 6 fF
per output rail.

[The sweep](run.py) changes the BSIM4 instance parameter `delvto`. Each
setting stays fixed through all five launches. The simulator reads the
overrides back before starting the transient.

* `all` shifts both NMOS devices in every evaluation stack, 180 devices.
  The keeper, assist, output and reset circuits retain their corner values.
* A clock shift applies to the 24 inverters along the traveling edge,
  including the extension that shapes the last pulses. A positive shift
  adds to NMOS thresholds and subtracts from PMOS thresholds. The pulse
  shaping gates retain their corner values.
* `split` shifts the seven carry relays and shifts the 14 upper operand
  relays in the opposite direction. It leaves the low sum relays,
  arithmetic gates and timing chain unchanged.

A shift in mV has no direct equivalent in percent delay. The
[measurements](results.json) compare each output rise with the matching
bit and launch in the nominal run of the same circuit. For a percent
change, the denominator is the nominal time from data rise to output
rise. The timing path uses the delay from `f0` to `f9`. The
`relay_change_pct` range compares individual input-to-output delays
on the same 28 relays across all five launches.

## Measure margin at a fixed sampling time

Launch `0+0`, `3+3`, `1+0`, `1+1`, `3+0` consecutively, then
drain. Both rails start low. Exactly one must pulse for each bit at every
gate on each launch. The checks include all rises and falls at half
supply, peak voltage of at least 90% of supply and the order of events
through the data and timing paths. A lost pulse invalidates the output
timing comparison for that run.

Take the latest rise and earliest fall of the 15 output pulses relative
to their launch clock edges. Sample at the midpoint of that interval
in the nominal run, separately for each corner and circuit. Keep this
offset across both stress signs. The margin is the smaller distance from
the sample to either endpoint. The `tap` fields repeat this calculation
relative to the last local timing pulse. Both are ideal observations.
See the [stored-result test](../arithmetic/README.md#check-the-stored-results)
for a separate measurement with input drivers and receiver latches.

| TT stress | Input-to-output delay change | Fixed sample margin |
| --- | ---: | ---: |
| No assist, data ±25 mV | −2.378% to +2.505% | 23.02 ps |
| Assisted, data ±25 mV | −0.949% to +0.705% | 61.06 ps |
| Assisted, data ±25 mV and timing ∓25 mV | −2.498% to +2.473% | 50.85 ps |
| No assist, data ±50 mV | −4.622% to +5.156% | 3.29 ps |
| Assisted, data ±50 mV | −1.987% to +1.236% | 54.39 ps |
| Assisted, data ±50 mV and timing ∓50 mV | −4.705% to +3.428% | 37.98 ps |

The nominal TT sample is 862.697 ps after launch without assist
and 783.007 ps with assist. In both cases, the next input arrives
before the sample.

The 3.29 ps margin at +50 mV is smaller than the 4 ps TT maximum
timestep. The [2 ps repeat](fine_results.json) gave 3.68 ps at the
original sampling time and 3.18 ps using its own nominal midpoint.
For the corresponding assisted case with a −50 mV timing shift,
the repeat gave 37.42 ps and 37.89 ps respectively. The sweeps
interpolate half-supply crossings. The FF and SS runs use maximum
steps of 3 ps and 8 ps respectively.

The same opposing 25 mV shifts changed the loaded timing path by
different amounts at each corner. The margins below take the worse of
the two directions. The unassisted control sees only the data shift.

| Corner | Launch interval (ps) | Data offset / width (ps) | Timing path delay change | Margin off / on (ps) |
| --- | ---: | ---: | ---: | ---: |
| TT, 1.80 V, 25 °C | 550 | 50 / 180 | −3.60% to +3.78% | 23.02 / 50.85 |
| FF, 1.95 V, −40 °C | 360 | 35 / 120 | −2.94% to +3.14% | 17.18 / 32.41 |
| SS, 1.40 V, −40 °C | 1600 | 130 / 500 | −8.00% to +9.39% | 50.42 / 97.71 |

At SS, the largest absolute output shift increased from 85.02 ps to
132.36 ps with assist. The assisted circuit still retained more
margin because its nominal half-supply window was wider, 426.48 ps
versus 270.88 ps.

Even under these opposing shifts, all three assisted result bits overlap
the next word's half-adder sum and carry for at least 97.84 ps at TT,
74.78 ps at FF and 143.90 ps at SS. This [overlap test](../arithmetic/README.md)
uses half-supply crossings. A zero in `next_half_adder_overlap_ps` means
the five active rails lack a shared high interval for at least one pair
of consecutive launches.

## Lose a pulse at the upper sum

At TT, apply +100 mV to the carry relays and −100 mV to both upper
operand relay columns. In the first launch without assist, `propf`
rises 681.18 ps after launch and stays high for 127.26 ps. The matching
`cinf` rises at 796.03 ps. Only 12.41 ps of overlap remains to discharge
the [XOR stack](../cells/dual.spice). Neither middle-bit rail reaches
half supply. This happens on all five launches, and the most significant
bit also loses one pulse. With assist the two XOR inputs overlap for
128.53–132.87 ps. All 15 outputs pass with 62.63 ps of sample margin.

Reversing the signs gives the same lost pulses without assist. With
assist, the XOR inputs overlap for 125.11–129.58 ps and the sample
margin is 67.14 ps.

At +200 mV on the carry relays and −200 mV on the upper operand relays,
the unassisted final carry relay also loses voltage swing. Four
pulses peak at 1.53–1.60 V, below the 1.62 V check. The assisted adder
still returns all five sums with 52.86 ps of margin. This deliberately
large perturbation probes the failure mode. The sweep found no assisted
failure and gives no bound between or beyond these settings.

These are deterministic mismatch tests of a schematic with ideal input
pulses. The sample is an observation at half supply. It excludes a
receiver's setup, hold and voltage requirements. The margins apply to
these transitions and settings only. The shifts have no assigned
probability, and the adder has different fanout and logic depth from
the [four-output tile](../tile/).

## Reproduce

From `wave-physical` with Python 3.10+, replay the [crossings](edges.json)
and check the source and deck hashes offline.

```sh
python3 -B -m unittest discover -s surfing/stress
```

Use ngspice with the [pinned SKY130 models](../README.md#reproduce) to
run the TT reference and one opposing shift with `--quick`, or omit it
for the full grid.

```sh
python3 -B surfing/stress/run.py --quick
python3 -B surfing/stress/run.py
python3 -B surfing/stress/run.py --fine
cmp surfing/stress/results.json build/surfing/stress/results.json
cmp surfing/stress/edges.json build/surfing/stress/edges.json
cmp surfing/stress/fine_results.json build/surfing/stress/fine_results.json
cmp surfing/stress/fine_edges.json build/surfing/stress/fine_edges.json
```

The quick run writes `quick.json` and `quick_edges.json` under
`build/surfing/stress/`. The full run writes `results.json` and
`edges.json` there. The `--fine` run repeats the TT nominal, +50 mV
and +100 mV split comparisons with a 2 ps maximum step. Each case also
leaves the SPICE deck, simulator log and crossings. The archived run
used ngspice 45.2.
