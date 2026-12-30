# Area with shared transmitters and 1.15 µm timing inverters

The [shared-transmitter tile](../optimized/README.md) needs an estimated
**159,672 µm²** of cells with a registered interface. Sharing each input
across four output pairs removes 412 relays and two logic levels. The net
saving is 32,371 µm² (16.9%) against the 17-tap tile with the same interface
allowance. The shared tile still uses **15.28×** the pre-filler area of
[routed `compact_cut15`](../../../wave-lab/reports/calibration/README.md),
13.22× `tile_cm3100` and 13.01× `tile_cm2700`.

## Compare the connected circuits

The [inventory](fanout.json) counts each cell in the SPICE deck. The
[dot](../io/FANOUT.md) has 32 two-pair transmitters. The shared tile has
64 four-pair transmitters. Both tile designs have 40 output latches.

| Component | Shared dot | Shared tile | 17-tap grouped tile |
| --- | ---: | ---: | ---: |
| Arithmetic gates and relays | 381 | 1,524 | 1,936 |
| Schematic MOS devices | 12,296 | 48,544 | 58,728 |
| Drawn transistor fingers | 12,882 | 49,864 | 60,480 |
| Total channel width (µm) | 14,591.34 | 57,158.96 | 68,303.84 |
| Drawn cells (µm²) | 38,529.45 | 151,235.05 | 183,325.82 |
| Balancing loads (µm²) | 1,463.90 | 6,215.96 | 6,496.23 |
| **Held-input total (µm²)** | **39,993.36** | **157,451.01** | **189,822.05** |
| Input and output flops plus clock (µm²) | 907.12 | 2,220.88 | 2,220.88 |
| **Total with interface allowance (µm²)** | **40,900.48** | **159,671.89** | **192,042.93** |

The device counts cover the held-input circuit. Each of the shared tile's
four spines uses four 0.8 µm inverters, thirty 1.15 µm inverters, four
0.7 µm end loads and 15 pulse shapers. The [1.15 µm drawing](../layout/taper.json)
uses the same 1.84 × 5.44 µm footprint as the [0.95 µm control](variants.json).
Widening the 120 later inverters adds 72 µm of channel width across both
polarities with no area change.

The [area method](README.md#capacitance-and-routing) budgets 296 balancing
loads on the shared tile. Its interface allowance adds 104 HD flops and
the 15 clock cells from `tile_cm3100`. These are estimates outside the
held-input deck. The four delay and driver pairs in the separate
[synchronous circuit](../sync/registered.py) are excluded. The figures
measure cell footprints before whitespace, routing or fillers.

The [loaded timing-chain experiments](../pulses/README.md) use TT/FF/SS
periods of 850/600/2600 ps and 800/550/2300 ps, plus [2450 ps at SS](../pulses/fanout_ss_2450_1_15.json).
For each period the [counter](fanout.py) generates a separate six-launch
arithmetic deck and verifies identical devices, wires and loads within
each graph. The 17-tap comparison uses [`grouped`](../tile/run.py) at
900/600/2700 ps. The connected deck hashes identify area models. Only
a matching transient and output check establishes a working launch rate.

## Price changes on their own graphs

* Replacing each 80.0768 µm² relay with the [45.0432 µm² static relay](../layout/relay.json)
  saves 5,009.80 µm² for 143 relays in the dot and 20,039.22 µm² for 572
  in the tile. The [850 ps comparison](../pseudo/fanout.py) uses a 0.95 µm
  tapered chain. The projected totals with interfaces are 35,890.67 and
  139,632.67 µm². The [pulse overlap checks](../pseudo/README.md) matter
  because an early pulse can disappear before its local tap rises.
* The [two receiver changes](../io/aperture.py) shift input width from
  PMOS to NMOS. All three drawings use 18 devices and 50.048 µm² per latch.
* The 12-tap graph has 54 three-input XORs per dot. Adding [two keepers](../fused/keeper.spice)
  per XOR preserves the [95.0912 µm² footprint](../layout/keeper.lef).
  The 216 replacements add 432 devices in a tile, leaving its area estimate
  at 116,090.09 µm². This is a separate graph with a [known failure without
  keepers](../optimized/fused_tt_dot4.json).
* On the original 1,936-gate [fixed-spine route](../wires/spines.json),
  [232 stronger data gates](../drive/results.json) cost 5,320.10 µm²,
  [nine stronger single-pair transmitters](../drive/tx_plan.json) cost
  157.65 µm² and [22 stronger timing drivers](../tree/spines_boost65_layout.json)
  cost 357.84 µm². The three estimates share a routing parasitics file.
  Reusing them on the 1,524-gate tile would require a new load analysis.

## Reproduce

From `wave-physical`, regenerate the area models offline. The comparison
exits silently when all hashes and areas agree.

```sh
python3 -B surfing/area/fanout.py
cmp surfing/area/fanout.json build/surfing/area/fanout.json
python3 -B -m unittest discover -s surfing/area
```
