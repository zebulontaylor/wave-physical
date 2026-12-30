# Shared transmitters in a connected arithmetic circuit

[The alternative graphs](../../../wave-array/surfing/OPTIMIZED.md) replace
the first two copy levels of the regular 2×2 tile. Each of the 64
[transmitters](../io/fanout.spice) shares the data input and two launch
NANDs across four pairs of output inverters. Each pair drives two product
gates. The full tile has 256 physical input pairs but only 64 launch pins.
A standalone dot has 32 transmitters with two pairs each.

The `fanout` tile uses two ordinary XORs per full adder. The
[three-input parity circuit](../fused/parity.spice) in `fused` has a
separate failure mode. A change on input C while B stays fixed can
fire the wrong rail because charge remains on an internal node.
The [settled arithmetic proofs](../../../wave-array/surfing/optimized.json)
cannot detect this history dependence.

## Two words in the full tile

The 1,524-gate `fanout` tile produced all four unsigned 10-bit sums on
each of six launches at each corner. Every run used four 15-tap timing
spines with 0.8 µm inverters for the first two pairs and 1.15 µm
thereafter. The [area estimate](../area/FANOUT.md) uses the same circuit
and adds an allowance for synchronous interfaces.

The table shows the minimum lead of the latest new transmitter pulse
over the first old output pulse. It also shows the minimum time all 40
stored bits stayed in the correct 10/90% bands on either side of the
read two root periods after launch. The read is an observation of the
asynchronous receivers. No clocked output flip-flop is in these decks.

| Corner | Period (ps) | Lead (ps) | Before read (ps) | After read (ps) | Burst energy per tile word (pJ) |
| --- | ---: | ---: | ---: | ---: | ---: |
| [TT, 1.8 V, 25 °C](fanout_tt_tile_taper_wn1.15_800ps.json) | 800 | 140.908 | 92.5 | 562.5 | 401.49 |
| [FF, 1.95 V, −40 °C](fanout_ff_tile_taper_wn1.15_550ps.json) | 550 | 36.165 | 156.5 | 297.5 | 458.28 |
| [SS, 1.4 V, −40 °C](fanout_ss_tile_taper_wn1.15_2450ps.json) | 2,450 | 524.615 | 251.0 | 1,751.0 | 316.34 |

At TT, 32 to 36 gates computing the old word stayed high throughout
each new input arrival interval. Another 24 arithmetic gates had yet to
fire. These counts exclude buffers. Even after all **256 new partial
products** had appeared, 16 old arithmetic gates had yet to fire and
the first old output was still at least 68.601 ps away. That lead was
278.859 ps at SS. At FF, the first old output sometimes arrived up to
8.244 ps before the last new product, with four old arithmetic gates
still pending. [Product and assist windows](rates/nominal.json) give
the five boundaries and a gate witness at each one.

The [faster launches](rates/README.md) keep the same 14 levels, timing
tree and receivers and change when the results are read.

## A wrong bit in the shorter reduction

At TT, the [connected dot](fused_tt_dot4.json) with the original
three-input parity gate stored 115 instead of 123 at 4200 ps. The failing
launch was the third of six, with input `0x0c09e8f3`. The operands of
cell 232 changed from `111` to `010`. Both words have odd parity.
Its true rail rose at 2878.688 ps. The false rail rose at 2967.057 ps,
74.154 ps before the true rail fell. Both pulses reached XOR 247 and
then buffers 274, 286, 297, 307 and 316. The receiver stored zero on
bit 3. The two samples bracketing the read agreed at the 10/90% limits.

The checker stops at the first invalid rail in wire order. Its diagnostic
names a different failure, a 1.0211 V pulse at `n129` on the fourth
launch. Across all six launches 35 of the 54 parity cells produced
incorrect rail sequences. These counts include errors propagated from
earlier cells. The [diagnostic](failure.py) reads the raw trace again to
follow an incorrect fanin from the first bad receiver.

## Hold the unselected drain high

The [keeper circuit](../fused/README.md) adds two cross-coupled PMOS
devices to each parity cell. With the same launches, clock, loads and
logic graph, the [repaired dot](fused_tt_dot4_keeper.json) passed every
pulse and receiver check at TT, 1.8 V and 25 °C.

| Read time (ps) | 2200 | 3200 | 4200 | 5200 | 6200 | 7200 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Unsigned reference | 0 | 900 | 123 | 552 | 471 | 471 |
| Original parity | 0 | 900 | 115 | 30 | 519 | 519 |
| With keepers | 0 | 900 | 123 | 552 | 471 | 471 |

All ten receiver bits in the repaired dot stayed in their settled
voltage bands for at least 682.5 ps before and 162.5 ps after each read.
At this period, the previous pulses had already fallen when the next
transmitter outputs rose. This is a functional control for the repair.
The [skew tests](../fused/README.md) examine the separate risk that
the three input pulses have too little time in common.

## Overlap successive dot products

At [720 ps](fused_tt_dot4_taper_keeper_wn1.15_720ps.json) with the
1.15 µm tapered chain, each of the next five words entered the logic
30.085 to 41.332 ps before the preceding word's first output. The
comparison uses the **latest** of all 64 new rail pairs. During those
input arrivals, 4 to 6 arithmetic gates still had the old pulse high
and 3 to 4 had yet to fire. These counts exclude buffers.

For example, on the third launch all active rails crossed half supply
between 1921.537 and 1923.939 ps. The old pulse at `t291` stayed high
from 1844.301 to 1998.344 ps. The first old result bit rose at
1954.024 ps. All six receiver words matched the 1 ns control at their
two-period read times. The narrowest settled intervals extended
142.5 ps before and 432.5 ps after the read. The burst consumed
436.38 pJ, or 72.73 pJ per launch.

At the fast corner, the same circuit at
[550 ps](fused_ff_dot4_taper_keeper_wn1.15_550ps.json) passed all
six reads with at least 289.1 ps before and 169.5 ps after each read.
Four old arithmetic pulses stayed high during each new launch, but
all old outputs had already risen. The latest new input followed the
first old output by 75.719 to 81.291 ps.

The six launches exercise a connected transistor schematic. In
[separate skew tests](../fused/witness115.json), the extracted keeper
missed all four limiting slow-corner pulses and was sensitive to
falling and rising edge rates at the fast corner.

## Reproduce the measurements

From `wave-physical`, use Python 3.10+ and ngspice with the
[SKY130 device models](../README.md#reproduce). Run one transient at a time.

```sh
python3 -B surfing/optimized/run.py dot4 --variant fused
python3 -B surfing/optimized/run.py dot4 --variant fused --keeper
python3 -B surfing/optimized/run.py dot4 --variant fused --keeper --taper --wn 1.15 --period 720
python3 -B surfing/optimized/run.py dot4 --variant fused --keeper --taper --wn 1.15 --corner ff --period 550
python3 -B surfing/optimized/run.py tile --variant fanout --taper --wn 1.15 --corner tt --period 800
python3 -B surfing/optimized/run.py tile --variant fanout --taper --wn 1.15 --corner ff --period 550
python3 -B surfing/optimized/run.py tile --variant fanout --taper --wn 1.15 --corner ss --period 2450
```

The first command drives the 11-level dot with a 1 ns clock and is
expected to exit nonzero. Add `--keeper` to substitute the
[cross-coupled keepers](../fused/keeper.spice) while retaining the same
graph and stimuli. It uses a separate `dot4_keeper/` directory. The last
three commands drive 14 levels of the full tile. Each run uses the same
[stimulus sequence](../../../wave-array/surfing/patterns.py) as the
`v1b` [control](../tile/run.py), including a repeated final launch.
A tap drives a tree with 64 slots. Each tile spine carries one dot's
logic and a quarter of the launch pins. The `--wn` option sets the
NMOS width of the spine inverters in µm. It defaults to 0.95.
With `--taper`, the first two inverter pairs keep a width of 0.8 µm.
All logic and timing cells use transistor models. The external clock
and operand sources are ideal. Added wiring capacitance is 1 fF per
data rail or 3 fF at a receiver input. Each receiver drives 6 fF.
Routing can change these schematic loads.

Look under `build/surfing/optimized/fused/tt/dot4/` and
`build/surfing/optimized/fanout/tt/tile_taper_wn1.15_800ps/` for the deck,
ngspice log, raw trace and measurements. A rejected pulse or storage
check writes `failure.json` and returns a nonzero status. A passing
run writes `results.json`. Add `--remeasure` to a command to
check the existing trace against the same deck.

Run `python3 -B surfing/optimized/archive.py` for the offline checks.
To regenerate an archived measurement, add `--capture` and the build
directory containing the corresponding `trace.raw` and JSON file.
For a `fanout` tile the command also saves transmitter, timing and
receiver crossings in `traces/` for the [independent checker](../../../wave-lab/reports/surfing/check/verify.py).
Once all three tile transients are available, run
`python3 -B surfing/optimized/assessment.py` to measure the product
and assist windows again.

The [measurement code](../tile/measure.py) compares each physical pair's
pulse sequence to the arithmetic for every launch. It checks pulse height,
polarity, return to zero and arrival relative to the corresponding timing
leaf. For each launch it checks the stored word two root periods later
and records the interval over which all receiver outputs stay within
10% of the expected supply rail. A positive `before_first_old_output_ps`
means the latest new transmitter output crossed half supply before the
first result bit of the preceding word. The overlap witness gives a
specific old-wave pulse that remained high across all new input rises.
Supply energy integrates the local VDD current over the entire burst,
including startup and drain. It excludes the ideal stimulus drivers.
