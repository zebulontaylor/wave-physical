# Selective storage for the carry-save dot product

Each rising edge launches four unsigned 4×4 products. All ten result flops
sample the sum two rising edges later. The circuit keeps the carry network and
replaces delay chains on finished bits. These designs need a timed model to
align successive words. A zero-delay simulation advances the wave paths early.

## Reproduce a layout

From `wave-physical`, configure [OpenROAD and SKY130](../../route/README.md)
and choose a fresh trial name beginning with `csax_`. This example routes
`latchleanfix` and checks both timing models.

```sh
python3 -B csa_explore/storage/route.py latchleanfix csax_retry
python3 -B csa_explore/storage/timing.py latchleanfix csax_retry
python3 -B csa_explore/storage/digital.py latchleanfix csax_retry
```

The router checks the plan against the original mapped Verilog hash. It
serializes OpenROAD with the other carry-save trials. The timing script
checks the routed graph against the planned branches, storage and clock
connections. Inspect `build/trials/csax_retry/route/dot4csa_wave/storage.json`
for signed Liberty windows, tool versions and input hashes. The digital
screen reads those same extracted timing files. See `digital.json` beside
`storage.json` for the gate-model windows. Each `storage/<corner>/` directory
has the per-bit slacks in `checks.json` and `digital_checks.json` respectively.

The `low` and `low3` tops are `dot4csa_pipe` and `dot4csa_low3_pipe`.
Their ordinary `timing.json` files support gate export. Use the storage
and digital screens for bounds because the paths take different numbers
of cycles.

## Storage choices

- `low` registers bits 0–3 on the next rising edge and keeps the
  [csa5](../../../wave-lab/reports/arithmetic/plans/csa5.json) chains
  on bits 4–9. The added bit 3 flop limits setup at SS. `low3` keeps
  that bit’s original delay chain and registers only bits 0–2.
- `latch` keeps the four rising flops and samples bits 4–9 with
  high-transparent `dlxtp_1` latches. `fall` uses falling-edge `dfrtn_1`
  flops with a shared `conb_1` tying reset high. Both retain one delay
  cell on bit 4. `latchpad` and `fallpad` add one more cell each on bits
  4, 5 and 6 to prevent an early overwrite at SS.
- `latchlean` uses [csa2](../../../wave-lab/reports/arithmetic/plans/csa2.json)
  instead. It keeps six internal `dlygate4sd3_1` cells and one on each of
  bits 4–9 before the latch. `latchleanpad` adds a shorter
  `clkdlybuf4s25_1` after the delay on each of bits 4, 5 and 6. In
  `latchleanfix`, bit 4 uses a second `dlygate4sd3_1` to hold the next
  word back until the latch closes.

## Signed Liberty windows

Periods are in ps at 50% duty. A reversed interval is empty. Area in µm²
includes clock cells before filler insertion. TT capacitance sums the root
and all clock-tree nets in fF, including dummy loads.

| Configuration | Area | Delays | Clock sinks | TT fF | TT | FF | SS |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `low` | 4671 | 136 | 46 | 235.5 | 3018–3615 | 1872–2291 | 13338–12977 |
| `low3` | 4803 | 148 | 45 | 244.1 | 3039–3588 | 1922–2275 | 12173–13258 |
| `latch` | 4340 | 94 | 52 | 242.0 | 3172–3804 | 1972–2328 | 13474–13278 |
| `fall` | 4405 | 94 | 52 | 238.1 | 3150–3766 | 1941–2334 | 13435–13160 |
| `latchpad` | 4395 | 97 | 52 | 243.9 | 3184–4268 | 1959–2606 | 13410–14852 |
| `fallpad` | 4463 | 97 | 52 | 238.5 | 3170–4142 | 1956–2576 | 13524–14768 |
| `latchlean` | 3545 | 12 | 52 | 234.8 | 3246–3834 | 1971–2324 | 14142–13580 |
| `latchleanpad` | 3578 | 15 | 52 | 239.8 | 3258–4174 | 1965–2590 | 14200–15264 |
| `latchleanfix` | 3578 | 15 | 52 | 237.7 | 3238–4162 | 1960–2576 | 14142–15276 |

Each layout uses one extracted RC network with the TT, FF and SS cell
libraries. No single period works across all corners. The SS window of
`latchleanpad` moves to 14689–16960 ps at 45% high duty and 13742–13876 ps
at 55%. A single SS period cannot cover both. Duty sweeps move the falling
edge with fixed extracted insertion delays. They exclude a duty controller
and clock variation.

## Gate-model windows

The [gate model](../gates/prepare.py) samples D at the clock edge. A negative Liberty hold check
can allow a change before that edge. At 14700 ps SS on `latchleanpad`,
[`store_4/D` rose 30 ps before the latch closed](../../../wave-lab/reports/dispersion/low_bits/witness.csv)
for launch 1115. The signed hold requirement was −801 ps and the model
captured the next word's bit 4.

The digital screen replaces each negative setup or hold requirement with
zero before adding 20 ps uncertainty. This requires D to be correct across
the sampling edge. The table gives the resulting periods in ps at 50% duty.

| Configuration | TT | FF | SS |
| --- | ---: | ---: | ---: |
| `low` | 3018–3594 | 1872–2264 | 13338–12977 |
| `low3` | 3039–3568 | 1922–2248 | 12173–13238 |
| `latch` | 3172–3736 | 1972–2312 | 13474–12954 |
| `fall` | 3150–3766 | 1941–2334 | 13435–13160 |
| `latchpad` | 3184–4174 | 1959–2596 | 13410–14778 |
| `fallpad` | 3170–4142 | 1956–2576 | 13524–14768 |
| `latchlean` | 3246–3548 | 1971–2302 | 14142–11970 |
| `latchleanpad` | 3258–4018 | 1965–2580 | 14200–13762 |
| `latchleanfix` | 3238–4088 | 1960–2564 | 14142–14900 |

`latchleanfix` has a window at each corner and saves 161 µm² relative to
the [registered cut](../../../wave-lab/reports/dispersion/tree_sta/layouts.csv).
Its TT minimum is 3238 ps versus 3444 ps for the cut. The repaired
[`compact_mix2` wave](../../../wave-lab/reports/dispersion/tree_sta/windows.csv)
has a smaller area of 3342 µm² and a signed TT minimum of 2705 ps.
At 14700 ps SS, `latchleanfix` has 100 ps digital hold slack. Its digital
SS range is empty at 55% high duty.

## Timing checks

For a launch at edge `n`, the low flops sample at `n+1`. With high fraction
`d`, the high latches close or the falling flops sample at `n+1+d`.
At every endpoint, the script checks late arrival against the intended edge
and early arrival of the next word against the same edge. It uses signed
Liberty checks for each transition, propagated clock skew, 20 ps uncertainty
and a further 20 ps separation guard at every combinational output. It also
checks electrical limits and characterized pulse widths. The latch library
specifies only a minimum high width.

The latch output must meet setup at `n+2` through both the opening edge
and late data. For hold at reopening, the check allows the earlier of
GATE-to-Q and D-to-Q from the rising edge, including the wire to the output
flop. At 3400 ps TT on `latchleanpad`, the signed reopening hold slack
is 209 ps and the digital slack is 189 ps. These bounds do not establish
pulse survival or the launch ID of a simulated result.
