"""Map and time a two-cycle validity bridge with an ungated clock."""

import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import report

TOP = "bridge_fast_wave"


def map_bridge(build, pdk):
    folder = build / TOP
    folder.mkdir()
    rtl = HERE / (TOP + ".sv")
    (folder / "rtl.sha256").write_text(report.digest(rtl))
    tt = pdk / (report.PREFIX + report.CORNERS[0] + ".lib")
    # Keep drain on its own O31AI path. Sharing the reset-masked D
    # inputs through a NOR3 adds a gate to the critical launch path.
    (folder / "map.ys").write_text(f"""read_verilog -sv "{rtl}"
synth -top {TOP} -flatten -noabc
dfflibmap -liberty "{tt}"
abc -dont_use {report.PREFIX}nor3_* -dont_use {report.PREFIX}lpflow_* -liberty "{tt}"
clean -purge
rename -enumerate
write_verilog -noattr -noexpr mapped.v
read_liberty -lib -ignore_miss_func "{tt}"
check -assert
tee -o stats.json stat -json -liberty "{tt}"
write_json mapped.json
""")
    report.run(["yosys", "map.ys"], folder, "yosys.log")


if __name__ == "__main__":
    if sys.argv[1:] == ["--map"]:
        map_bridge(Path(os.environ["WAVE_BUILD_DIR"]), Path(os.environ["SKY130HD"]).resolve())
    else:
        report.RTL = HERE / (TOP + ".sv")
        report.TOPS = {TOP: "tile_clk"}
        report.ASYNC = {TOP: {"run"}}
        report.main()
