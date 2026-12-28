# Route the dot product and shifter

Run these commands from the `wave-physical` root with Yosys, OpenSTA (`sta`)
and a built OpenROAD checkout. Use the checkout's `test/sky130hd` directory
for both mapping and routing. It contains the LEFs, Liberty files, power grid,
routing settings and extraction rules used here.

```sh
export OPENROAD_ROOT=/path/to/OpenROAD
export OPENROAD="$OPENROAD_ROOT/build/bin/openroad"
export SKY130HD="$OPENROAD_ROOT/test/sky130hd"
python3 scripts/screen.py
route/run.sh
python3 scripts/screen.py --routed
```

The default commands process `dot4` and `sll`. To run only one pair, pass the
same `--design` option at every step. For the optional parity comparison, use

```sh
python3 scripts/screen.py --design parity
route/run.sh --design parity
python3 scripts/screen.py --design parity --routed
```

If the OpenROAD binary requires `libyaml-cpp.so.0.7`, point the loader at a
matching build for the routing command alone.

```sh
LD_LIBRARY_PATH="/path/to/yaml-cpp-0.7/build${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" route/run.sh
```

The first screen maps each top. Routing reads `build/<top>/mapped.v` and writes
to `build/route/<top>/`. Rerun routing after remapping. The final screen uses
`routed.v` and `routed.spef` together and writes `timing.json` in that directory.
The `mapped.sha256` file identifies the input used for a completed route.

## What to inspect

* `openroad.log` records the tool version, placement, clock tree, final
  `ROUTE` line and extracted TT timing. The script stops on unrouted nets,
  router DRC violations or remaining antenna violations. Inspect `drc.rpt`
  and `antenna.rpt` after a routing failure.
* `routed.odb` and `routed.def` include tap and filler cells. The timing netlist
  omits those physical cells and retains clock buffers and antenna diodes.
  CTS can add dummy loads named `clkload*`. Their outputs are disconnected,
  so they can appear as unannotated drivers in the parasitic report.
* A zero router DRC count covers only the rules OpenROAD checks. In
  `v2.0-27801-ge06ca0f5f2`, warning `DRT-0349` identifies skipped
  `LEF58_ENCLOSURE` rules without `CUTCLASS` on `mcon` and `via` through
  `via4`. This flow does not run foundry DRC or LVS.

## Comparison assumptions

All tops use a 150 µm square die and a nominal 130 µm square core.
OpenROAD snaps rows to the site grid and places pins independently for each
top. The flow preserves mapped data paths and builds a clock tree at TT
(25 °C, 1.80 V). It applies no wave-specific delay balancing or timing repair.
The 10 ns clock with a 0.1 ns input transition sets a reference for
register-to-register timing. I/O delays are unconstrained.

OpenRCX extracts one interconnect model from `sky130hd.rcx_rules` at index 0.
The routed screen propagates clocks and reuses that SPEF at TT, FF
(−40 °C, 1.95 V) and SS (−40 °C, 1.40 V). These corners vary cell delays
while keeping the extracted interconnect fixed. They leave RC variation and
hot-temperature timing untested.
