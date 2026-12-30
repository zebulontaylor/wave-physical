# Place a circuit with selected FAST connections

Use a gate assignment from the [surfing compiler](../compile/README.md) to
place the exact circuit that will run in SPICE. Each `off` AND or relay uses
a [static master](../fast_cells/static.lef) with no FAST pin. The compiler
builds pulse branches and leaves only for transmitters and timed gates.
The inverter chain still spans the full graph depth so a later bank can
receive a pulse even when an intermediate level has no timed gates.

From `wave-physical`, use Python 3.10+ and a C++17 `g++`. This example
creates an `off` assignment for the four-product dot. The same commands
accept a saved plan for the same graph.

```sh
work=$(mktemp -d)
graph=surfing/compile_route/evidence/partition/dot4_wave.json
vectors=surfing/compile_dot/dot4_wave.hex
plan="$work/off.json"
python3 -B - "$graph" "$plan" <<'PY'
from pathlib import Path
import json
import sys
from surfing.compile.emit import graph_hash
from surfing.compile.fast_select import select

g = json.loads(Path(sys.argv[1]).read_text())
plan = dict(graph_sha256=graph_hash(g), selection=select(g, "off"))
Path(sys.argv[2]).write_text(json.dumps(plan))
PY
python3 -B -m surfing.fast_route "$graph" "$vectors" "$work/place" --fast-plan "$plan" --inputs-only
python3 -B -m surfing.fast_route "$graph" "$vectors" "$work/place" --fast-plan "$plan" --check
```

In `place/preflight.json`, expect 64 `sand_static` cells, 52 `sbuf_static`
cells and 30 leaf inverters (`inv_240`). The `occupied_um2` entries count the
actual LEF widths of logic, timing and I/O cells. `placed_core_area_um2`
also includes unused sites. In `graph.json`, the first logic tap `b0_1`
has no loads because all first-level ANDs are static. The next tap still
serves the timed second level. The [placement checks](../compile_route/README.md#what-the-placement-checks)
cover every data pair, including those with no timing input.

To route, set [the OpenROAD environment](../../route/README.md) and use a
fresh directory. The [shared launcher](../compile_route/EXECUTE.md) serializes
physical jobs. Use the same plan, vectors, seed and utilization with
`--check` to verify the inputs, placement and extracted wiring.

```sh
python3 -B -m surfing.fast_route "$graph" "$vectors" "$work/route" --fast-plan "$plan"
python3 -B -m surfing.fast_route "$graph" "$vectors" "$work/route" --fast-plan "$plan" --check
python3 -B -m surfing.compile "$graph" "$vectors" --fast-plan "$plan" --route "$work/route" --out "$work/tt"
```

The last command tests the routed circuit at TT. Inspect `tt/results.json`
for pulse and read failures. Measure launch rate and energy per result
from the simulated burst. Use the original assignment when replaying new
vectors so the SPICE pins match the SPEF.
