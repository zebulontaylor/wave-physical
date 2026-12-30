"""Compare the receiver models to the original bridge and tile clock SPEFs."""

import json
import re
from collections import Counter
from math import isclose

from source import ARCHIVE, ROOT, hd, load


def check(path, hashes, port, net, primary, output, fanout, diodes):
    for name in ("routed.v", "routed.spef"):
        if hd.digest(path/name) != hashes[name]:
            raise ValueError(f"{path/name} changed")
    text = (path/"routed.spef").read_text()
    if "*C_UNIT 1 PF" not in text or '"PIN_CAP NONE"' not in text:
        raise ValueError("expected pF and no library pin caps")
    caps = {line.split()[0]: float(line.split()[-1][:-1]) for line in load() if line.startswith("C")}
    for name, cap, sinks, antennas in [(port, caps[primary], 1, int(port == "clk")),
                                       (net, caps[output]-3*fanout, fanout, diodes)]:
        key, = re.findall(rf"^\*(\d+) {name}$", text, re.M)
        pf, ports = re.findall(rf"^\*D_NET \*{key} (\S+)\n\*CONN\n(.*?)^\*CAP", text, re.M | re.S)[0]
        loads = Counter(re.findall(r"^\*I \S+ I \*D sky130_fd_sc_hd__(\w+)$", ports, re.M))
        if (not isclose(float(pf)*1000, cap) or
                loads != Counter(clkbuf_4=sinks, diode_2=antennas)):
            raise ValueError(f"wire or inputs changed at {name}")
        print(f"{name} {cap:g} fF, {sinks} buffers, {antennas} diodes")


def main():
    bridge = json.loads((ROOT/"clock/results.json").read_text())["wave_clock_bridge"]
    tile = json.loads((ARCHIVE/"summary.json").read_text())
    check(ROOT/"build/clock/initial/route/wave_clock_bridge", bridge["sha256"],
          "tile_clk", "clknet_0_tile_clk", "Cbridge", "Cbx", 2, 0)
    check(ROOT/"build/trials/tile_cm3100/route/tiledcompact_wave", tile["sha256"],
          "clk", "clknet_0_clk", "Ctile", "Ctx", 8, 3)


if __name__ == "__main__":
    main()
