"""Check the 1.15 µm TX4 timing chain at 850, 600 and 2600 ps."""

from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.io import accelerated, fanout

TABLE = "pulses/widths.json"


def hashes():
    paths = (TABLE, "io/accelerated.py", "io/fixed.py")
    return fanout.hashes() | {p: sha256((fanout.SURF / p).read_bytes()).hexdigest() for p in paths}


def main():
    fanout.sweep.fetch_models()
    dest = fanout.BUILD / "fixed.json"
    fanout.BUILD = fanout.BUILD / "fixed"
    table = accelerated.profile(TABLE)
    start = hashes()
    rows = []
    for c in fanout.CORNERS:
        text, meta = accelerated.deck(c, 4, TABLE)
        p = table[c]["period_ps"]
        if p != fanout.TAPERED_PERIOD[c]:
            raise ValueError("unexpected test interval")
        t, tr = fanout.simulate(c, f"tx4_{p}", text, meta)
        row = dict(
            corner=c,
            pairs=4,
            shared=True,
            period_ps=p,
            wire_um=0,
            extracted=False,
            deck_sha256=sha256(text.encode()).hexdigest(),
        )
        row.update(fanout.measure(c, p, meta, t, tr))
        rows.append(row)
        print(c, row["launch_to_data_ps"], row["data"]["width_ps"], flush=True)
    result = fanout.report(rows)
    if start != hashes():
        raise ValueError("timing sources changed")
    result.update(
        source_sha256=start,
        step_ps={c: table[c]["step_ps"] for c in table},
        wn_um=float(accelerated.WIDTH),
    )
    dest.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(dest)


if __name__ == "__main__":
    main()
