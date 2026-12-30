# Fetch SKY130 HD timing libraries

Use the [pinned Liberty files](https://github.com/fossi-foundation/skywater-pdk-libs-sky130_fd_sc_hd/tree/9cb2d7cb8ed4619094263614039a61b6b2d22a88/timing)
to vary process, voltage and temperature on the same routed netlist and SPEF.
Run from `wave-physical` with Python 3.10+ and curl.

```sh
python3 pvt/lib/fetch.py
python3 pvt/lib/fetch.py --check
```

The first command downloads missing files into `build/pvt/lib/` (197 MiB)
and verifies the [manifest](manifest.json). The second repeats the checks
offline. Both check SHA-256, library names, operating conditions, supply rails,
units and the sequence of cell, pin and timing groups. A hash mismatch stops
the run. Move the named file out of the cache and rerun the first command.

The 16 revision 1 libraries use the nonlinear delay model (NLDM), with
time in ns, capacitance in pF and voltage in V. The separate `ccsnoise` files
add noise models at two existing points. They supply no additional corners.

| Process | Temperature | Supplies in the 1.40–1.95 V screen |
| --- | ---: | --- |
| FF | −40 °C | 1.56, 1.65, 1.76, 1.95 V |
| FF | 100 °C | 1.65, 1.95 V |
| TT | 25 °C | 1.80 V |
| TT | 100 °C | 1.80 V |
| SS | −40 °C | 1.40, 1.44, 1.60, 1.76 V |
| SS | 100 °C | 1.40, 1.60 V |

The two additional SS libraries at −40 °C and 1.28 or 1.35 V have
`in_range: false`. Report them separately. Each point is a characterized
combination. The files do not establish behavior between points.

## Compare against the frozen controls

Point `SKY130HD` at the [three OpenROAD libraries](../../README.md#map-and-time-the-designs).
The command below verifies their original hashes and compares their NLDM
timing groups, pin functions, directions, capacitances and limits with the
matching upstream points.

```sh
python3 pvt/lib/fetch.py --check --controls "$SKY130HD"
```

The comparison normalizes decimal formatting and skips CCS noise stages
in the frozen FF file. The upstream FF and SS headers include default wire
loads absent from the controls. Use the routed SPEF and check parasitic
coverage when comparing path delays. The comparison excludes wire loads,
power tables and bias pin metadata.
