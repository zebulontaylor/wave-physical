# Compare read margins and energy after routing

The same two lowered graphs ran through four [placement and routing
settings](../compile_route/README.md#choose-placement-and-recovery-options).
All eight layouts passed both six-word bursts at TT, using a 720 ps
period and the original cell sizes. The [extracted routes](../compile_route/evidence/routes/)
include resistors, capacitances to ground and explicit coupling.

The default route's training inputs set one read delay per graph.
The [adder](evidence/routed/readout/add8_wave_tt_plan.json) uses
1653.75 ps and the [Hamming-distance block](evidence/routed/readout/small_hd_wave_tt_plan.json)
uses 1170 ps. Every layout used that same delay on its held-out burst.
The training reports describe the midpoint of each run's own measured
window. The [tests](test_evidence.py) also check that the fixed delay
fits inside every training window with 20 ps to spare on each side.

The table shows held-out observations. **Gap** is the shortest time
from the last input fall at any gate to the first input rise of its
next word, at half supply. The Q margins show the least time stable
before and after the read. Energy per launch divides integrated VDD
energy by six, including startup and drain. It excludes the ideal
drivers. One Hamming launch computes four distances.

| Block and layout | Wire (µm) | Gap (ps) | Q margins (ps) | pJ/launch |
| --- | ---: | ---: | ---: | ---: |
| [Adder, default](evidence/routed/add8_wave_tt_holdout.json) | 8464.82 | 108.527 | 246.25 / 193.75 | 38.9410 |
| [Adder, place](evidence/routed_place/add8_wave_tt_holdout.json) | 8350.86 | 99.949 | 241.25 / 188.75 | 39.0670 |
| [Adder, guides](evidence/routed_guides/add8_wave_tt_holdout.json) | 8516.08 | 109.908 | 246.25 / 193.75 | 39.0768 |
| [Adder, both](evidence/routed_both/add8_wave_tt_holdout.json) | 8311.36 | 106.807 | 246.25 / 183.75 | 39.1350 |
| [Hamming, default](evidence/routed/small_hd_wave_tt_holdout.json) | 3285.69 | 269.143 | 282.5 / 285.0 | 12.2360 |
| [Hamming, place](evidence/routed_place/small_hd_wave_tt_holdout.json) | 3368.09 | 276.847 | 282.5 / 285.0 | 12.2658 |
| [Hamming, guides](evidence/routed_guides/small_hd_wave_tt_holdout.json) | 3285.35 | 272.884 | 282.5 / 286.5 | 12.2256 |
| [Hamming, both](evidence/routed_both/small_hd_wave_tt_holdout.json) | 3356.88 | 274.452 | 282.5 / 285.0 | 12.2668 |

The combined adder layout saved 153.46 µm of wire. Its measured energy
increased by 0.50% and its smaller read margin fell by 10 ps. The default
adder used the least energy. Guide repair alone gave the Hamming block
the lowest energy and retained its smaller read margin. The differences
are specific to this seed, timing and data.

Across the four adder layouts, at least 15 arithmetic gates still held
an old pulse throughout every new input launch. A previous receiver
had already seen a result before the last new input rose. Each new
word therefore overlapped part of the previous one. The Hamming
layouts had handoffs with no old arithmetic pulse high.

## Reproduce a row

Start with the original graphs and [generate the route](../compile_route/)
at seed 37. Use the suffix and options below for each output directory.
Here `--optimize` is the **placement** option on `surfing.compile_route`.
Keep the graph and its cell types fixed.

| Layout | Directory suffix | Placement and routing options |
| --- | --- | --- |
| Default | none | defaults |
| Place | `_place` | `--optimize` |
| Guides | `_guides` | `--guides` |
| Both | `_both` | `--optimize --guides` |

Follow the [replay commands](README.md#replay-extracted-wires) for
the default route. For each variant, change the route directory and
the two output directories on the `surfing.compile` commands. Keep
the default route's read delay for the held-out inputs. Each physical
route has a different fingerprint, so the prediction audit accepts
only training and test data from the same layout.

## Select a clock on the fixed hardware

For a separate test of [automatic timing selection](../../../wave-lab/reports/surfing/training/AUTOMATIC.md),
the [block driver](../../../wave-lab/scripts/surf_block.py) generated a
six-launch training burst with seed 1 and a disjoint six-launch burst
with seed 2. It kept the original adder graph, cell inventory and SPEF
at all three corners. Only the training burst contributed to the
period search and the choice of read delay. Each clock below used
50% duty and a +70 ps data offset.

The Q reserve subtracts the 20 ps read guard and the
[phase uncertainty](../../../wave-lab/reports/surfing/training/search.py)
from the smaller Q margin. A positive reserve cannot compensate for
an electrical fault on an internal wire.

| Block | Corner | Period (ps) | Read (ps) | Held-out Q reserve (ps) | Decision |
| --- | --- | ---: | ---: | ---: | --- |
| [Adder](evidence/automatic/add8_wave_tt/summary.json) | TT | 680 | 1615 | 165.5 | Pass |
| [Adder](evidence/automatic/add8_wave_ff/summary.json) | FF | 430 | 1027.96875 | 93.53125 | Pass |
| [Adder](evidence/automatic/add8_wave_ss/audit.json) | SS | 2160 | 4995 | 523 | Reject |
| [Hamming](evidence/automatic/small_hd_wave_tt/summary.json) | TT | 640 | 1120 | 200.5 | Pass |

At TT the adder's [first training trial](evidence/automatic/add8_wave_tt/training_640_320_70.json)
at 640 ps failed reset on pair 67 and at a sink on gate 90. The search
advanced to 680 ps before opening the held-out burst. At SS the
[first training trial](evidence/automatic/add8_wave_ss/selection.json)
passed. All 54 held-out output bits then matched, but
[pair 144 and its sink](evidence/automatic/add8_wave_ss/diagnostics.json)
never went low enough between launches 2 and 3. The best simultaneous
low at the receiving pin was 0.547 V against a 0.140 V limit. This
disqualified the selected clock. The run produced no passing summary.

With the original layouts available, run from `wave-lab`. Replace
`tt` with `ff` or `ss` for the other corners. Expect a nonzero status
and an inhibited read at SS. The archived SS audit was computed with
`predict.py` on the failed holdout and the original training plan.

```sh
routes=../wave-physical/build/surfing/compile_route
runs=$(mktemp -d)
python3 -B scripts/surf_block.py --auto --screen --mapper generic --scheduler balanced \
    --manifest ../wave-eda/surfing/lower/add8.json --rtl ../wave-eda/surfing/lower/add8.sv \
    --route "$routes/add8_wave" --corner tt --out "$runs/adder"
python3 -B scripts/surf_block.py --auto --screen --mapper generic --scheduler balanced \
    --example --auto-vectors --route "$routes/small_hd_wave" --out "$runs/hamming"
```

### Extend the training data

The second SS experiment uses both earlier bursts for training. It
keeps the physical route and the automatic clock search fixed. Seed 3
provides six new inputs, excluding all twelve earlier words. The earlier
holdout is now regression data and no longer measures transfer.

The [expanded search](evidence/automatic/add8_wave_ss_expanded/selection.json)
rejected 2160 ps in training. The same sink failed after launch 8,
with a residual 0.546 V. The next period, 2400 ps, passed training
and fixed the read delay at 5100 ps. The [six new words](evidence/automatic/add8_wave_ss_expanded/holdout.json)
passed at that delay with 657 ps of Q reserve and 416.505 ps minimum
inter-word gap. The worst sampled reset was 0.00145 V. This recovery
uses a previously observed failure in training. It leaves the original
2160 ps rejection in force.

From `wave-lab` with the preceding `routes` and `runs` variables set,
use the adder graph proved by the TT driver above.

```sh
cat "$runs/adder/training.hex" "$runs/adder/holdout.hex" > "$runs/twelve.hex"
(
    cd ../wave-eda
    python3 -B -m surfing.vectors "$runs/adder/logic/add8_wave.json" \
        --out "$runs/fresh.hex" --holdout "$runs/twelve.hex" --seed 3 --count 6
)
python3 -B scripts/surf_block.py --auto --screen --mapper generic --scheduler balanced \
    --manifest ../wave-eda/surfing/lower/add8.json --rtl ../wave-eda/surfing/lower/add8.sv \
    --route "$routes/add8_wave" --corner ss --train "$runs/twelve.hex" \
    --holdout "$runs/fresh.hex" --out "$runs/expanded"
```

### Challenge the same read on a longer burst

The longer burst excludes the first three generated bursts and both
[fixed arithmetic bursts](../../../wave-eda/surfing/lower/examples.py).
That leaves 26 distinct words on the exclusion list. The
[16 new words](evidence/automatic/add8_wave_ss_expanded/long.json)
passed with 144 correct Q bits, 2,544 driver pulses and a minimum
401.84 ps inter-word gap. The [audit](evidence/automatic/add8_wave_ss_expanded/long_audit.json)
confirmed code 136 with 657 ps Q reserve. These words exercised
378 of the 390 gate input patterns counted across the graph.
That count includes combinations that may be unreachable.

Generate the additional words with seed 4 and retain the read delay
from the twelve-word training run. Continue in `wave-lab`.

```sh
base="$runs/expanded"
graph="$base/logic/add8_wave.json"
(
    cd ../wave-eda
    python3 -B -m surfing.lower.examples --out "$runs/fixed"
    cat "$base/training.hex" "$base/holdout.hex" \
        "$runs/fixed/add8_wave.hex" "$runs/fixed/add8_wave_holdout.hex" > "$runs/seen.hex"
    python3 -B -m surfing.vectors "$graph" --out "$runs/long.hex" \
        --holdout "$runs/seen.hex" --seed 4 --count 16
)
(
    cd ../wave-physical
    python3 -B -m surfing.compile "$graph" "$runs/long.hex" --out "$runs/long" \
        --route build/surfing/compile_route/add8_wave --corner ss \
        --period 2400 --high-ps 1200 --offset-ps 70 --read 5100
)
python3 -B reports/surfing/training/predict.py "$base/training_2400_1200_70" \
    "$base/plan.json" --holdout "$runs/long" --save "$runs/long_audit.json"
```
