# Place a compiled block with registered I/O

Start with [a lowered graph and packed vectors](../compile_route/README.md).
Set the [OpenROAD environment](../../route/README.md), including an absolute
`SKY130HD`. Even a placement-only build reads the HD cell LEF. These commands
run in `wave-physical` and use a fresh output directory.

```sh
d=../wave-eda/build/surf_lower
top=small_hd_wave
out=build/surfing/compile_io
python3 -B -m surfing.compile_io.route "$d/$top.json" "$d/$top.hex" "$out/${top}_plan" --optimize --inputs-only
python3 -B -m surfing.compile_io.route "$d/$top.json" "$d/$top.hex" "$out/${top}_plan" --optimize --check
python3 -B -m unittest -v surfing.compile_io.test_place
```

`preflight.json` reports bank counts, row counts, occupied area by cell family
and the area available on the snapped site grid. The `boundary` entry includes
the launch, spine and capture cells. `graph.json` records nominal
`core_um` as width and height, and `hd_rows` as bottom and top row counts.
Each HD site measures 0.46 by 2.72 µm. The generated core cells occupy
double-height sites.

## How the placement follows the circuit

[The placer](place.py) keeps the relative positions and orientations of the
[custom core](../compile_route/place.py). It shifts the core up to make room
for the launch banks. Each band has an even number of rows so the boundary
rails coincide at VSS. An odd custom row count needs one extra double row.
The placer adds space if needed to respect the requested utilization ceiling.

- Launch banks use one or two columns of inverter, latch and driver chains
  around each clock buffer. The placer picks the shorter arrangement across
  the available width. It assigns chains to slots using their transmitter
  pin positions and the longest driver-to-pin distance. Spine drivers sit in
  the rows next to the custom core.
- A graph with [duplicated input pairs](../compile_tx2/__init__.py) still
  uses one launch chain per logical input. Its driver connects to every
  transmitter for that bit. The two pairs from a `surf_tx2` share one pulse
  and each has independent true and complement wires.
- Capture banks follow receiver positions. Each clock leaf sits on the row
  above its register group. Both strips wrap onto additional rows as needed.
- Data ports use distinct metal-2 tracks on the bottom and top edges. Control
  inputs use metal-3 tracks on the left. If a bank exceeds the available
  width or an edge runs out of tracks, `--attempts` lets the router retry
  with more sites.

## Route and replay

Run the locked router in a separate output directory. Use the same options
for `--check`. To replay different inputs, `--check-hardware` rebuilds the
original plan from `training.hex` and checks the new circuit against the
routed devices and coupled SPEF.

```sh
python3 -B -m surfing.compile_io.route "$d/$top.json" "$d/$top.hex" "$out/$top" --optimize --attempts 3
python3 -B -m surfing.compile_io.route "$d/$top.json" "$d/$top.hex" "$out/$top" --optimize --check
python3 -B -m surfing.compile_io.route "$d/$top.json" "$d/${top}_holdout.hex" "$out/$top" --check-hardware
```

The [Hamming](evidence/routes/small_hd_wave.json) and
[adder](evidence/routes/add8_wave.json) audits report the rail counts, cell
areas, routed nets and connected signal pins. The audit
compares both DEF files with the regenerated placement and checks the
power rails, metal-2 clearance and extracted connections. Timing and output
correctness still require a transient simulation.
