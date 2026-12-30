# Retain pulse boost on the carry chain

The [relay and AND library](relay_and.json) removes a pair of 0.8 µm
NMOS devices from every relay and AND. The two 1.2 µm PMOS precharge
devices in each gate remain on the moving timing signal. The 54 majority
gates and both kinds of parity gates keep their boost devices. In a
four-product dot this saves **256 transistors and 495.4752 µm²** compared
with the [folded cells](../cell_shrink/README.md).

## Test the replacements on fixed wires

With the [folded dot's signal wires](../folded_rc/README.md) and 680 ps
between launches, the smaller relays and ANDs reduce simulated supply
energy by **21.2%** on the standard burst and **21.3%** on the carry
burst. These runs replace 128 cell models at their old signal pins.
The 2,159 wire resistors, 2,803 ground capacitors, 7,775 coupling
capacitors and all 259 other cells stay unchanged.

| Burst | Common ten-bit Q band (ps) | Minimum data peak (V) | Minimum timing leaf peak (V) | Minimum TX lead (ps) | Supply energy per launch (pJ) |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Folded standard](../folded_rc/evidence/routed_tt680.json) | 1,832.5–2,042.5 | 1.65863 | 1.66949 | 119.493 | 70.122 |
| [Smaller relay and AND, standard](evidence/relay_and_standard_680.json) | 1,847.5–2,042.5 | 1.66128 | 1.67402 | 111.760 | 55.258 |
| [Folded carry](../folded_rc/evidence/routed_carry680.json) | 1,877.5–2,042.5 | 1.65401 | 1.66942 | 119.617 | 70.029 |
| [Smaller relay and AND, carry](evidence/relay_and_carry_680.json) | 1,892.5–2,037.5 | 1.65539 | 1.67395 | 115.789 | 55.126 |

The replacements pass the 1,960 ps read, the 1,950 ps alternate and
the 2,000 ps center used by the [folded cross-check](../rc_crosscheck/tt680/shared.json).
Each read requires valid values 20 ps before and after its center.
The 2,000 ps center has only 17.5 ps of extra hold margin across
these two bursts. Three periods would be 2,040 ps and would fail.
All new transmitters beat the first preceding result at the receivers
in all ten handoffs. One of 320 standard partial products trails that
first result by 1.835 ps, less than a 5 ps simulation step. All 320
carry partial products lead by at least 15.751 ps.

The [dot checker](../compact_rc/dot.py) checks rail selection,
90% peaks, reset below 10%, held inputs, receiver capture and
overlap. The circuit uses SKY130 TT at 1.8 V and 25 °C, ideal supplies,
30 ps input ramps centered 70 ps after the root, and 6 fF Q loads.
Energy integrates supply current over the entire run, including startup
and drain, divided by six. It excludes the ideal sources' drive energy
and external registers. These few words cannot establish PVT, local
variation or a complete tile's timing margin.

## Where the energy goes

In the [original folded dot](evidence/fixed_original_motion.json)
the [±20 ps launch perturbation](../routed_tracking/README.md) gives a
38.22 ps median separation at the transmitters and 6.23 ps at the
receivers. Both the [early](evidence/fixed_original_early.json) and
[late](evidence/fixed_original_late.json) cases pass at 680 ps spacing.
This establishes the control for timing correction. The smaller
library has only the nominal launch tests above. Its correction under
this same perturbation remains unmeasured.

On the [640 ps calibration burst](evidence/phase.json), 16 of 182
candidate gates cross 50% before their own timing pin on every word.
None crosses before the timing pin starts to rise through 10%.
A change in rail ordering alone cannot establish that a boost device
has no effect. Compare actual device changes at fixed input histories.

When `fast` rises it drives a boost transistor on **both** rails.
On the unselected output, the inverter still pulls down. The boost
device then conducts from VDD toward that low output. The
[metered replay](evidence/current.json) resolves this current separately
on each rail of first AND 64 and final relay 294. The table gives
mean energy per launch in fJ at the cell supply pin.

| Cell | Original total | Boost on selected rail | Boost on unselected rail | Total with boost gates grounded | Total with devices removed |
| --- | ---: | ---: | ---: | ---: | ---: |
| AND 64 | 203.05 | 0.20 | 111.38 | 91.58 | 88.80 |
| Relay 294 | 204.72 | <0.01 | 115.82 | 89.03 | 87.59 |

Each [meter](current.py) inserts a 0 V series source at the VDD pin
and one at each boost diffusion tied to VDD. It integrates the supply
voltage times branch current between the midpoints of successive
timing low intervals. The first and last intervals reach the ends
of the simulation. This separates the two boost branches from the
total, which already includes both. The measured current excludes
the timing drivers and the cells loading the output wires.

The inputs, timing and nearby wires replay 45 original voltages.
Ten unrecorded wire points use the nearest sample on the same net,
at most 2.11 Ω away. The two outputs retain eight wire resistors,
65 capacitors and the original three transistor loads. The unmodified
replay reproduces all 12 selected half-supply crossings within 0.11 ps.
Grounding the boost gates delays the AND by at most 1.11 ps and the
relay by at most 0.39 ps. Removing the devices and using new cell
parasitics moves those edges by up to 2.13 and 1.53 ps respectively.
All 36 pulses across the three cases pass. Relay peaks reach 1.91 V
with an ideal 1.8 V supply. These two probes explain the local current
path. The table above uses complete-dot simulation for total savings.

## Why the majority gates keep boost

First remove boost on all relays, ANDs and majority gates. Run the entire
dot with [new cell parasitics](trimmed.spice) at the pins of the
[existing folded wire network](../folded_rc/README.md). On the six
standard sums 0, 900, 123, 552, 471 and 471 the 640 ps test passes.
Changing only the operands to produce 0, 900, 511, 512, 511 and 512
exposes a failure. All data and timing pulses meet the peak, recovery and
ordering checks, yet stored bit 8 fails to clear on both 511 → 512 changes.

| Period | Inputs | Common ten-bit Q band (ps) | RX8 reset widths on 511 → 512 (ps) | Supply energy per launch (pJ) |
| --- | --- | ---: | ---: | ---: |
| 640 ps | [Standard](evidence/all_standard.json) | 1,872.5–1,997.5 | — | 48.322 |
| 640 ps | [Carry](evidence/all_carry.json) | None | 99.785, 100.144 | 48.227, failed |
| 680 ps | [Carry](evidence/all_carry_680.json) | None | 120.388, 117.781 | 48.496, failed |

Even the 120.388 ps pulse reaches 1.755 V while the stored Q stays
above 1.78 V in the read guard. A threshold crossing and a recovered
spacer alone do not establish that the receiver captured an event.
The carry inputs served as a holdout for the first change. They guided
the decision to put the majority boosts back.

### Local carry replay

The [replay](replay.py) connects majority gates 275, 288 and 300 to
parity gate 305 and receiver 8. Three other fanout cells remain active.
It retains 20 wire resistors and 121 capacitors. Ideal sources replay
61 boundary voltages from the 640 ps failed run, including local timing,
operands and coupled neighbors. Fourteen unsaved aggressor points use
the nearest recorded voltage on their own net, up to 13.1 Ω away.
Only the three serial majority cells change between these cases.
Maximum transient steps are 5 ps for the original dot and 2 ps for
the replay.

| [Majority cells](evidence/replay_640.json) | First 511 → 512 reset at 50% (ps) | Q8 misses at 1,900 / 1,920 / 1,940 ps |
| --- | ---: | ---: |
| Smaller layout with boost omitted | 100.099 | 2 / 2 / 2 |
| Folded layout with NMOS boost gates grounded | 96.566 | 2 / 2 / 2 |
| Folded layout with boost enabled | 190.324 | 0 / 0 / 0 |

The first replay reproduces the failing reset width within 0.32 ps.
Grounding the boost gates keeps their diffusion capacitance and the
folded cell wiring. It changes the gate loading on the timing input.
That replay also loses a receiver pulse and has undersized pulses.
Restoring boost widens the reset enough to switch the latch twice.
The fixed incoming waveforms isolate the local effect. They exclude
changes to shared timing and neighboring cells elsewhere in the dot.

## Cell area and routing

| Master | Count per dot | Folded sites | Without boost | Savings per dot (µm²) |
| --- | ---: | ---: | ---: | ---: |
| Relay | 58 | 9 | 8 | 145.1392 |
| AND | 70 | 12 | 10 | 350.3360 |
| Majority | 54 | 16 | 15 | 135.1296 if removed |

Each site measures 0.46 × 5.44 µm. The [generator](layout.py) widens
the first diffusion interval of the relay by 50 nm for via access.
It uses the [folded placer and router](../cell_shrink/fold.py) for the
other cells. Both the [three-cell reduction](trimmed.json) and the
[relay and AND reduction](relay_and.json) include all five arithmetic
masters. Their Magic checks cover DRC, pin access, GDS readback and
individual MOS connectivity, dimensions and body connections.
Each KLayout test checks 20 touching instances after like implants
are joined across empty field. Both arrays have zero markers.

The proposed held-input dot occupies 10,482.5536 µm² of cells. Four
copies plus the [5,014.8096 µm² boundary](../area/COMPACT.md#local-tx2)
would occupy 46,945.0240 µm². This is a cell-area estimate. Pin locations
move and a new route is required to obtain the actual wiring.

## Reproduce

Run the offline checks from `wave-physical`.

```sh
python3 -BS -m unittest surfing.relay_trim.test_relay_trim
```

To regenerate the libraries, use the [Magic and KLayout setup](../layout/README.md#rebuild-and-check).
Keep each profile in its own directory because master names match.

```sh
dir=$(mktemp -d /dev/shm/relay_trim.XXXXXX)
for lib in trimmed relay_and; do
  nice -n 12 python3 -BS surfing/relay_trim/layout.py --out "$dir/$lib" --profile "$lib"
  for ext in json lef spice; do
    cmp "$dir/$lib/$lib.$ext" "surfing/relay_trim/$lib.$ext"
  done
done
```

Rebuild the [folded dot](../folded_rc/README.md), its two 640 ps
bursts and its 680 ps standard burst. Set `folded_runs` to the directory
holding `routed_tt640`, `routed_carry640` and `routed_tt680`. Each
simulator invocation needs a new output directory.
Use `--measure-only` on `deck.py` to recheck an existing simulation.

```sh
nice -n 12 python3 -BS surfing/relay_trim/deck.py all standard carry --scratch "$dir"
nice -n 12 python3 -BS surfing/relay_trim/deck.py all carry --period 680 --scratch "$dir"
nice -n 12 python3 -BS surfing/relay_trim/phase.py "$folded_runs" all --scratch "$dir"
nice -n 12 python3 -BS surfing/relay_trim/replay.py --scratch "$dir"
nice -n 12 python3 -BS surfing/relay_trim/deck.py relay_and standard carry --period 680 --scratch "$dir"
nice -n 12 python3 -BS surfing/relay_trim/current.py "$folded_runs/routed_tt680" --scratch "$dir"
nice -n 12 python3 -BS surfing/relay_trim/routed.py --scratch "$dir"
```
