# Delay the carry fork in `csa1`

A single fixed `dlygate4sd3_1` at `_493_` reduces the TT internal period floor
from 3168 to 2923 ps. Delaying `_492_` as well lowers it to 2845 ps. The
[original route](../../../wave-lab/reports/dispersion/tree_sta/README.md)
still needs output alignment. With the delay pair at 3 ns, the last safe
capture for bit 0 is 3821 ps, while bit 8 first becomes safe at 4209 ps.
The intended capture is at 6 ns.

## Timing at TT

All times are in ps. The span is the latest D arrival rounded up minus the
earliest rounded down. The bit bound is the minimum launch period that
leaves room for an independent capture phase at that bit. It includes the
receiver setup and hold requirements and 20 ps uncertainty on each check.
The internal floor adds a 20 ps guard and 20 ps uncertainty to the widest
combinational output interval.

| Change at `_493_` | Bit 8 span | Bit 9 span | Bit 8 bound | Bit 9 bound | Internal floor |
| --- | ---: | ---: | ---: | ---: | ---: |
| Original | 3036 | 3128 | 3117 | 3192 | 3168 |
| Add 11.36 fF | 2960 | 3052 | 3040 | 3117 | 3092 |
| `buf_1` | 2960 | 3052 | 3041 | 3116 | 3092 |
| `buf_1` with 2 fF on X | 2947 | 3039 | 3028 | 3103 | 3079 |
| `dlygate4sd1_1` | 2871 | 2917 | 2955 | 2982 | 2957 |
| `dlygate4sd3_1` | 2804 | 2883 | 2884 | 2948 | 2923 |
| `dlygate4sd3_1` at both forks | 2804 | 2777 | 2884 | 2841 | 2845 |
| `dlxtn_1` at 3000 ps | 2799 | 2877 | 2878 | 2942 | 2918 |
| `dlxtn_1` at both forks, 3444 ps | 2793 | 2765 | 2872 | 2830 | 2833 |

The direct load moves the first fall at `_493_/Y` from 1225 to 1282 ps
and the last rise from 2793 to 2950 ps. That widens the fork by 100 ps.
The output spans shrink because the latest paths still start at `b[3]`
and go through `_488_/Y`.

After one long delay, the earliest bit 8 path starts at `a[15]` and goes
through `_491_/Y`. Bit 9 takes `_492_/X` from the same input. Adding the
second delay redirects bit 9 through `_486_/Y` and `_497_/Y`. The limiting
internal pin moves from `_501_/Y` to `_498_/Y`. The pair adds 20.02 µm² of
cells. Its internal floors at FF and SS are 1628 and 13,720 ps.

## Latch timing

At 3000 ps, the falling clock reaches the single latch at 1902 ps.
The earliest Q falls at 2199 ps after 297 ps of gate-to-Q delay. The last
D rise arrives at 2683 ps and reaches Q at 3067 ps. Setup and hold leave
at least 569 ps of slack after uncertainty. The second latch at `_492_`
misses setup by 85 ps at this period. Its margin becomes 359 ps at
3444 ps. The pair adds 30.03 µm² of cells and two clock loads.

The static model keeps the original extracted fanout and adds a local
2 Ω, 0.15 fF wire on each new data input. It taps the bit 8 and 9 clock
leaf near the receivers with the same wire estimate for each latch.
OpenSTA propagates both clock edges and recalculates the leaf load.
The latch checks use 50% duty cycle and recover setup slack against the
closing edge from the low pulse width and the opening edge time.

## Measured cells

The [transistor sweep](../cell/arrivals.csv) drives each cell with the
original `_493_` arrival times and 100 ps data slew. At TT it uses a
3200 ps period with nominal boost at 1600 ps. For each polarity,
`inject.py` selects the first and last measured crossing within the
corresponding input range. It passes those crossings and their 20–80%
slews to OpenSTA at the input to the original fanout tree.

| TT cell | Fork span (ps) | Bit 8 span (ps) | Bit 9 span (ps) | Internal floor (ps) |
| --- | ---: | ---: | ---: | ---: |
| Fixed inverter pair | 1570.5 | 2921 | 3014 | 3054 |
| Fixed pair with 20 fF between inverters | 1495.2 | 2804 | 2883 | 2923 |
| Two assist fingers with 20 fF | 1333.6 | 2804 | 2883 | 2923 |
| Four assist fingers with 20 fF | 1289.6 | 2804 | 2883 | 2923 |
| Four assist fingers with 32 fF | 1234.7 | 2804 | 2883 | 2923 |

The four-finger 20 fF cell narrows the fork by 281 ps relative to the
fixed pair. The fixed 20 fF load already shifts both early paths onto
other inputs, so all three boosted versions reach the same bit spans.
The 20 fF fixed and four-finger cells also tie at FF and SS. Their
bit 8 and 9 spans are 1615 and 1667 ps at FF and 13,848 and 13,881 ps
at SS. The [split SS run](../cell/README.md) reproduced the same phase
crossings and downstream estimates. The FF 20 kΩ RC case
failed phase checks, so its downstream estimate is blank.

This estimate holds the input times fixed. It omits the effect of the
new cell's input capacitance on `_493_` and uses isolated phase crossings.
Check the pulse tests separately before using the cell on a stream.

## Reproduce

Run from `wave-physical` with OpenSTA 2.7.0 and `SKY130HD` pointing to
the libraries used in `build/trials/csa1/route/dot4csa_wave`. The scripts
verify the source hashes. The raw case checks all 252 internal outputs
and all 40 receiver checks against the saved timing data.

```sh
flock /tmp/wavepipe-csa-explore.lock python3 -B csa_explore/fork/run.py
flock /tmp/wavepipe-csa-explore.lock python3 -B csa_explore/fork/inject.py csa_explore/cell/arrivals.csv
```

Find the per-corner bounds and full paths in `build/csa_fork/results.csv`
and the measured-cell estimates in `build/csa_fork/injected.csv`. The
individual run directories include the modified netlist, SPEF, arrivals,
paths, and clock and latch reports.
