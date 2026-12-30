# Select FAST connections for a four-product dot

With placement estimates for the wires, the repaired circuit fits in
24 rows and delivers **78.39 Gdots/s/mm²** at one dot every 720 ps.
The fully timed Weak circuit needs 25 rows and delivers 72.55 Gdots/s/mm².
Both compute the same unsigned four-product sum and return all ten bits
at a fixed read delay. [Both routes failed training at 720 ps](routed_reject.json).

The [compiler](../../compile/README.md#select-which-gates-receive-fast)
starts with a [proved graph](../../compile_route/evidence/partition/dot4_wave.json)
of 242 gates across 11 levels. Its 32 dual-output transmitters supply
64 rail pairs. The search chooses which ANDs and relays can use
[static cells](../../fast_cells/README.md) without the FAST timing pulse.
It keeps timed bias on parity and majority gates.

## Default loads

All four variants trained on [six launches](../dot4_wave.hex) and
kept their own read delay for the same [six new launches](../dot4_wave_holdout.hex).
The simulations use the compiler's default lumped loads. Each area
comes from a separate placement of the simulated circuit.

| Circuit | Static gates | Cell area (µm²) | Placed area (µm²) | Gdots/s/mm² | Read (ps) | Power (mW) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Folded | 0 | 10,978.03 | 20,169.34 | 68.86 | 1792 | 89.43 |
| Weak | 0 | 10,482.55 | 19,143.36 | 72.55 | 1787 | 62.39 |
| Select | 116 | 10,282.36 | 18,705.44 | 74.25 | 1820 | 57.19 |
| Compact | 88 | 9,721.82 | 17,716.99 | 78.39 | 1755 | 53.99 |

Select replaces 64 first-level ANDs and 52 internal relays with static
cells. Compact bypasses 28 of those relays, leaving 214 gates. Both
reduce the number of timing leaf inverters from 43 to 30. Weak and
Compact also passed the [carry burst](carry.hex) with these loads.

## Placement wiring and repair

With resistance and ground capacitance estimated from placed pins,
Compact failed on the carry burst. At the 437 → 512 transition,
the false rail of XOR gate 276 peaked at 1.61996 V, below the 1.62 V
minimum. The checker flagged the pair at `t276` and receiver 8. There
was no common read interval for all ten bits.

The search used that burst for training. It restored timed recharge on
the two nearest static drivers, relays 274 and 275. The [repaired graph](graph.json)
and [plan](plan.json) retain 86 static gates and 128 timed gates.
The [gate map](gate_map.csv) links each original gate to its new ID
or identifies the relay that was removed.
The two extra FAST connections fit in the same 17,716.99 µm² core.

Both circuits trained on the eight carry words. The [12 fresh inputs](fresh.hex)
exercise 511 → 512 and 512 → 511 as well as 0 → 800. The read delay
comes from training. The margins give the shortest stable Q intervals
before and after that read across the fresh burst.

| Circuit | Placed area (µm²) | Gdots/s/mm² | Read (ps) | Before / after (ps) | Power (mW) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Weak | 19,143.36 | 72.55 | 1950 | 117.5 / 112.5 | 69.26 |
| Repaired | 17,716.99 | 78.39 | 1912 | 84.5 / 85.5 | 61.77 |

The repaired circuit passed all 120 stored bits. It drew 10.8% less
power than Weak and delivered 8.1% more dots per second per mm².
Its smaller read margin still exceeded the 20 ps guard on both sides.

## Where the cell area goes

The 86 static gates make up 40.2% of the 214 logic gates and 21.0%
of the cell area. Both rails still need drivers. The [static AND](../../fast_cells/README.md)
uses a NAND and an inverter on one rail, a NOR and an inverter on
the other. That takes 12 transistors, compared with 10 in the
[Weak AND](../../boost_power/weak.json). Both fit in 10 sites. Both
relay versions use eight transistors in eight sites.

| Repaired dot | Cells | Area (µm²) | Share |
| --- | ---: | ---: | ---: |
| XOR and majority gates | 114 | 4,399.22 | 45.3% |
| Static ANDs and relays | 86 | 2,041.96 | 21.0% |
| Transmitters and receivers | 42 | 1,841.77 | 18.9% |
| Timing distribution | 87 | 1,128.58 | 11.6% |
| Timed ANDs and relays | 14 | 310.30 | 3.2% |
| Total | 343 | 9,721.82 | 100% |

Removing 28 relays saves 560.54 µm². Pruning 13 leaf inverters and
three branch inverters saves another 200.19 µm². Together these account
for the entire 760.73 µm² reduction from Weak. The
[tile chart](../../../../wave-lab/build/pareto.html#surfing) projects
four independent copies at 38,887.30 µm² of cells. Its area excludes
placement whitespace and external registers.

## Routed wires

The [Weak route](route_weak.tar.xz) and [repaired route](route_repaired.tar.xz)
use seed 38. The layouts reserve more rows for routing. Weak occupies
27 rows (21,958.56 µm²) and the repaired circuit occupies 26 rows
(20,429.59 µm²). Each archive includes the routed DEF, coupled SPEF
and audit. Replay uses the extracted resistance, ground capacitance
and coupling at the individual pins.

At 720 ps with a 360 ps high phase, [both circuits failed the carry burst](routed_reject.json).
All eight stored sums matched in each run, but the two rails overlapped
at driver 151 in Weak and driver 141 in the repaired circuit. The checker
also detected overlap at the consuming gates. Shortening the high phase
to 265 ps on the repaired route [produced a runt timing pulse](routed_narrow.json) at `f136`
and a missing pulse at receiver 7. No common read interval remained.

At [820 ps with a 360 ps high phase](routed.json), Weak passed all
eight training launches and all 12 fresh launches at a fixed 1,990 ps
read. The fresh burst had 152.5 ps of margin before the read and 147.5 ps
after it. Weak delivered 1.220 Gdots/s, or **55.54 Gdots/s/mm²** of
routed core, at 61.28 mW and 50.25 pJ per occupied period.

The repaired circuit passed the same training burst at 1,965 ps but
returned 640 for the first 512 in the fresh burst. On that 511 → 512
transition, the zero rail of gate 272 reached 1.480 V and bit 7 stayed
high. There was no common read interval. The [chart](../../../../wave-lab/build/pareto.html#surfing)
therefore shows the repaired placement estimate and the passing Weak
route separately. The [single-rail comparison](../../single_rail/README.md)
uses the same arithmetic and the same two input bursts.

## Measurement

The [comparison data](comparison.json) cover TT at 1.8 V and 25 °C,
50% duty, a +70 ps input offset and a 5 ps maximum timestep. The
checker requires all pulses, resets and stored bits to pass, including
20 ps of valid samples on each side of every read.

At 720 ps, throughput is 1.389 Gdots/s. Density divides the launch rate by the full
placed core area, including empty sites, transmitters, timing cells
and receivers. [Power](../../compile_energy/intervals.py) divides mean
VDD energy per occupied period by the period. With launches numbered from
zero, it averages periods 3–5 for the six-word burst and 3–11 for the
12-word burst. This excludes fill, drain and ideal source drivers.
The read observes asynchronous storage. Each result covers the tested
inputs at one corner. External capture hardware requires a separate
check. To view the [dot comparison](../../../../wave-lab/build/pareto.html#dot),
run `make pareto-view` in `wave-lab`.

## Reproduce

From `wave-physical`, use the [compiler prerequisites](../../compile/README.md)
and a C++17 `g++`. The [benchmark](../fast_dot.py) reuses the archived
Folded and Weak training reports for the default loads. It writes
`comparison.json` in the run directory. Use `--measure-only` to check
the saved samples and recompute the comparison.

```sh
python3 -B -m unittest surfing.compile_dot.test_fast_dot
work=$(mktemp -d)
python3 -B -m surfing.compile_dot.fast_dot "$work"
python3 -B -m surfing.compile_dot.fast_dot "$work" --measure-only
```

To regenerate the starting graph from RTL and run the placement search,
use a fresh directory.

```sh
w=$(mktemp -d)
d=surfing/compile_dot
g=surfing/compile_route/evidence/partition/dot4_wave.json
(
    cd ../wave-eda
    python3 -B -m surfing.lower frontend/dot4.json ../wave-array/rtl/dot4.sv \
        --mapper auto --scheduler auto --score energy --duplicate --capture-lead 2 \
        --out "$w/lower"
)
cmp "$w/lower/dot4_wave.json" "$g"
python3 -B -m surfing.compile.fast_search "$g" "$d/fast/carry.hex" \
    "$d/fast/fresh.hex" "$w/search" --period 720 --compact --placement-rc
```

Expect a failed first trial and a passing second trial in
`$w/search/trials.json`. The search saves the selected graph and plan
alongside `summary.json` with the fresh-burst metrics.

### Replay the routes

Run this Bash script from `wave-physical`. It extracts both route
archives into a fresh directory. For each circuit it trains on the
carry burst at 820 ps with a 360 ps high phase, then fixes the read
for the fresh burst. The [remeasurement](../routed_fast.py) checks the
route audit and both transients and writes one JSON report per circuit.
It records a failed training run without requiring a fresh burst.

```bash
set -eu
d=surfing/compile_dot/fast
w=$(mktemp -d)
for kind in weak repaired; do
    tar -xJf "$d/route_$kind.tar.xz" -C "$w"
done

replay() {
    local kind=$1 period=$2 high=$3
    local name="${kind}_${period}_${high}"
    local train="$w/spef_$name-training" fresh="$w/spef_$name-fresh"
    local graph=surfing/compile_route/evidence/partition/dot4_wave.json
    local flags=(--weak) paths=()
    if [[ $kind == repaired ]]; then
        graph="$d/graph.json"
        flags=(--fast-plan "$d/plan.json")
        paths=(--graph "$graph" --plan "$d/plan.json")
    fi
    local opts=("${flags[@]}" --route "$w/route_$kind" --period "$period" --high-ps "$high")
    if python3 -B -m surfing.compile "$graph" "$d/carry.hex" "${opts[@]}" --out "$train"; then
        local delay
        delay=$(python3 -c 'import json, sys
print(json.load(open(sys.argv[1]))["read_ps"])' "$train/results.json")
        python3 -B -m surfing.compile "$graph" "$d/fresh.hex" "${opts[@]}" \
            --read "$delay" --out "$fresh" || test -s "$fresh/results.json"
    fi
    python3 -B -m surfing.compile_dot.routed_fast "$w" --kind "$kind" \
        --period "$period" --high-ps "$high" "${paths[@]}" \
        --training "$train" --fresh "$fresh" --out "$w/result_$name.json"
}

replay weak 820 360
replay repaired 820 360  # The fresh burst fails and the command exits with status 1.
```

To reproduce the failed training runs, use `replay weak 720 360`,
`replay repaired 720 360` or `replay repaired 720 265` in the same
shell. Each writes its report and exits with status 1.
