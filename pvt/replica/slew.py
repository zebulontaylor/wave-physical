"""Measure the routed tile with separate, load-dependent clock transitions."""

from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import shutil

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from pvt.datapath import measure as sta
from gate import launch, models, trial
from screen import check_annotation, digest, dump, run


def pulse_widths(path, period_ps):
    """Recover source requirements by polarity from the checked 10 ns report."""
    widths = {}
    for line in path.read_text().strip().splitlines()[3:]:
        _, polarity, _, _, slack, _ = line.split()
        key = polarity.strip("()")
        # OpenSTA prints slack in ns to 0.1 fs. Include the same uncertainty
        # used by check_pulses and round outwards to the next femtosecond.
        need = 5000000 + sta.UNCERTAINTY * 1000 - Decimal(slack) * 1000000
        widths[key] = max(widths.get(key, 0), int(need.to_integral_value(rounding="ROUND_CEILING")))
    if (2 * max(widths.values()) + 999) // 1000 != period_ps:
        raise ValueError(f"{path}: inconsistent high and low clock requirements")
    return widths


class Tile:
    """Use the frozen tile layout and bank identities for every slew pair."""

    def __init__(self):
        design = "tile_cm3100"
        self.route, self.cells, self.info = sta.prepare(design, None)
        self.reference = sta.read(sta.DESIGNS[design] / "timing.json")

    def measure(self, work, library, rise_ps, fall_ps):
        work = work.resolve()
        work.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.route / "routed.v", work / "routed.v")
        tagged, model = models.generate(library, {kind for kind, _ in self.cells.values()})
        with TemporaryDirectory(dir=work) as tmp:
            lib = Path(tmp) / library.name
            lib.write_text(tagged)
            run(["sta", "-no_init", "-threads", "1", "-exit", str(HERE / "slew.tcl")],
                work, "sta.log", TOP=self.info["top"], NETLIST=str(self.route / "routed.v"),
                PARASITICS=str(self.route / "routed.spef"), LIB=str(lib), INTERNAL="1",
                RISE_NS=str(rise_ps / 1000), FALL_NS=str(fall_ps / 1000), WAVE_CLOCK_PORT="clk")
        if "Warning:" in (work / "sta.log").read_text():
            raise ValueError(f"check warnings in {work / 'sta.log'}")
        check_annotation(work / "parasitics.rpt")
        raw = (work / "raw.sdf").read_text()
        sdf, coverage = trial.delays(raw, self.cells, self.info["captures"], model)
        (work / "gate.sdf").write_text(sdf)
        dump(work / "annotation.json", dict(coverage, sdf_sha256=digest(work / "gate.sdf"),
                                             raw_sdf_sha256=digest(work / "raw.sdf")))
        row = sta.characterize(work, self.info, self.reference, library)
        if row["slew_or_cap_violations"]:
            raise ValueError(f"check electrical limits in {work / 'limits.rpt'}")
        capture = self.info["captures"][0]
        row["capture_latency_fs"] = launch.clock_insertions(sdf, [capture])[capture]
        row["pulse_fs"] = pulse_widths(work / "pulse.rpt", row["pulse_min_period_ps"])
        return row
