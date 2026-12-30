# Reconcile the routed tile areas

The [shared-transmitter route](../wires/fanout.json) matches the
[earlier estimate](FANOUT.md) exactly at **157,451.0080 µm²**. It places
2,736 cells on 286,925.1840 µm² of rows. The [DEF recount](routes.json)
checks the site coordinates, widths, overlap and cell totals independently
of the wire report. Each route uses the 0.95 µm timing inverter family.
The [1.15 µm version](../layout/taper.json) has the same cell dimensions.
The layouts alone establish no timing result for either size.

| Tile | Held cells incl. padding (µm²) | Routed rows (µm²) | Cells with register budget (µm²) | Rows at same utilization (µm², projected) |
| --- | ---: | ---: | ---: | ---: |
| [Shared TX4](../wires/fanout.json) | 157,451.0080 | 286,925.1840 | 159,671.8880 | 290,972 |
| [Raised pins](../wires/full_raised.json) | 190,224.9408 | 341,657.6768 | 192,445.8208 | 345,647 |
| Extra drive, inputs only | 202,038.7712 | — | 204,259.6512 | — |

The routed circuits include transmitters, static receivers and pulse trees.
The 296 synthetic balancing loads on TX4 occupy 6,215.9616 µm². The other
graphs have 308 loads occupying 6,496.2304 µm². Each rounded slot matches
the [HD load allowance](README.md#capacitance-and-routing). The custom routes
have no separate filler, endcap or substrate tap cells.

The register budget adds 64 launch and 40 capture `dfxtp_1` cells
(2,081.9968 µm²) plus 138.8832 µm² for the 15 local clock cells of
`tile_cm3100`. This excludes the separate synchronous test's four delay
and driver pairs. These registers and clock wires have no placement in
either route. Dividing the budgeted area by the measured utilization
(54.88% or 55.68%) gives the last column.

The [raised-pin route](../wires/README.md) adds 402.8864 µm² over the
189,822.0544 µm² grouped design. Three shapers and 17 tree inverters
double in width and seven transmitters gain drive. The deferred
`full_drive` input graph (`physical_ready`) widens the other 57 transmitters
and 408 data gates, and adds 136 inverters to the pulse stop inputs.
Its area comes from those master counts only.

## Compare equal external interfaces

Both reference DEFs have 95 rows of 564 HD sites, or **67,039.2960 µm²**.
The cell totals below agree with the routed netlists including clock
trees and antenna diodes. They exclude row fillers, 873 tap cells per tile
and off-tile calibration. All comparisons use 64 input bits and 40 output
bits. The registered cut also has 60 internal flops.

| Routed reference | Cells (µm²) | TX4 register budget / reference | TT / FF / SS period (ps) |
| --- | ---: | ---: | ---: |
| [Registered cut](../../../wave-eda/variation/results/compact_cut15_bounds.json) | 10,452.5248 | 15.28× | 3200 / 2000 / 13500 |
| [Wave `tile_r3`](../../../wave-lab/reports/calibration/robust/validation/README.md) | 11,184.4768 | 14.28× | 3000 / 1900 / 12400 |

`tile_r3` costs 7.0% more than the registered cut. The periods use the
same ±5% data variation and 20 ps added skew screen. Both launch four
dots per period with two cycles of latency. The pulse routes have no
equivalent registered timing result at these guards.

## Recheck

Run `python3 -B surfing/area/routes.py` from `wave-physical` to verify
the saved counts and print the comparisons offline. With the original
build directories and [`SKY130HD`](../../route/README.md) available, read
the DEFs, netlists, input deck loads and LEFs again with the commands below.

```sh
python3 -B surfing/area/routes.py --capture
cmp surfing/area/routes.json build/surfing/area/routes.json
```
