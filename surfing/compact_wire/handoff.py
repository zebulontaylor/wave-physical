"""Compare the next launch with the prior word at physical receiver pins."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact_wire.run import BUILD, HERE
from surfing.tile.trace import edges, payload_sha256, read_raw


def compare(run, raw):
    if run["verdict"] != "pass" or run["annotation"].get("ideal"):
        raise ValueError("expected a passing routed trace")
    if payload_sha256(raw) != run["samples_sha256"]:
        raise ValueError("trace differs from measured run")
    source = run["source"]
    period = source["period_ps"]
    roots = [source["rise_ps"]+i*period for i in range(len(source["words"]))]
    time, signals = read_raw(raw, source["stop_ps"])

    def mark(pins, ratio):
        rises = [(t, p) for p in pins for t in edges(time, signals[p], ratio*run["supply_v"])["rise_ps"]]
        if len(rises) != len(roots):
            raise ValueError(f"incomplete pulse group {pins}")
        return sorted(rises)

    def vectors(groups, ratio=.5):
        return list(zip(*(mark(pins, ratio) for pins in groups), strict=True))

    tx = vectors([(f"t{i}", f"n{i}") for i in range(run["quality"]["transmitters"]["groups"])])
    launches = vectors([(f"f{4*i}",) for i in range(run["launch"]["transmitters"])], .1)
    rx = vectors([(f"pin_xrx{i}_one", f"pin_xrx{i}_zero")
                  for i in range(run["quality"]["receiver_inputs"]["groups"])])
    rows = []
    for i, (prev, products) in enumerate(zip(run["half_supply"]["tx"],
                                             run["half_supply"]["products"], strict=True), 1):
        low, high = min(tx[i]), max(tx[i])
        if [low[0], high[0]] != prev["input_span_ps"]:
            raise ValueError("TX indexing changed")
        opened = max(launches[i])
        first, last = min(rx[i-1]), max(rx[i-1])
        product = products["input_span_ps"][1]
        rows.append(dict(new_launch=i, root_ps=roots[i], last_launch_10=opened,
                         first_tx_50=low, last_tx_50=high, last_product_50_ps=product,
                         first_old_rx_50=first, last_old_rx_50=last,
                         launch_before_first_rx_ps=round(first[0]-opened[0], 3),
                         tx_before_first_rx_ps=round(first[0]-high[0], 3),
                         tx_before_last_rx_ps=round(last[0]-high[0], 3),
                         products_before_last_rx_ps=round(last[0]-product, 3)))
    if len(rows) != len(roots)-1:
        raise ValueError("missing adjacent launch")
    return rows


def measure(name):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise ValueError("expected a single run name")
    path = BUILD/name
    text = (HERE/"evidence"/f"{name}.json").read_bytes()
    if text != (path/"results.json").read_bytes():
        raise ValueError("rerun differs from the saved result")
    run = json.loads(text)
    result = dict(summary_sha256=sha256(text).hexdigest(), samples_sha256=run["samples_sha256"],
                  period_ps=run["source"]["period_ps"], adjacent=compare(run, path/"trace.raw"))
    (path/"handoff.json").write_text(json.dumps(result, indent=2)+"\n")
    return result


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("name")
    print(json.dumps(measure(parser.parse_args().name), indent=2))
