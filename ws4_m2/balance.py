"""Choose discrete input delays using an extracted column as the timing model."""
from collections import Counter
from functools import lru_cache
from surfing.single_rail import map as mapper


def balance(d, data, early, late, stage=0):
    # Approximate the change in each pin's arrival from the change at its
    # driver. Re-extraction is necessary because the load and slew change.
    drivers, arcs, endpoints = {}, {}, []
    for c in d["cells"]:
        name, kind, pins = c["name"], c["type"], c["pins"]
        if kind == mapper.RELAY:
            if c["stage"] == stage:
                endpoints.append(name + "/D")
            continue
        op = mapper.output_pin(kind)
        drivers[pins[op]] = name + "/" + op
        arcs[drivers[pins[op]]] = [name + "/" + k for k in pins if k != op]
    source = {c["name"] + "/" + pin: drivers[net] for c in d["cells"]
              for pin, net in c["pins"].items() if net in drivers}
    count = Counter()
    # Estimated min/max delay per clkdlybuf4s25_1 in ps at TT.
    delay_ps = (232, 268)

    @lru_cache(None)
    def delta(pin, sense):
        if pin in arcs:
            inputs = arcs[pin]
            extreme = (min, max)[sense]
            old = extreme(data[k][sense] for k in inputs)
            new = extreme(data[k][sense] + delta(k, sense) for k in inputs)
            return new - old
        return (delta(source[pin], sense) if pin in source else 0) + count[pin] * delay_ps[sense]

    def path(pin):
        while True:
            if pin in arcs:
                pin = min(arcs[pin], key=lambda k: data[k][0] + delta(k, 0))
            else:
                yield pin
                if pin not in source:
                    return
                pin = source[pin]

    for _ in range(256):
        for end in sorted(endpoints, key=lambda k: data[k][0] + delta(k, 0)):
            if data[end][0] + delta(end, 0) >= early:
                break
            for pin in list(path(end)):
                count[pin] += 1
                delta.cache_clear()
                if all(data[k][1] + delta(k, 1) <= max(late, data[k][1]) for k in endpoints):
                    break
                count[pin] -= 1
                delta.cache_clear()
            else:
                continue
            break
        else:
            break
        if min(data[k][0] + delta(k, 0) for k in endpoints) >= early:
            break
    return {k: v for k, v in sorted(count.items()) if v}


def insert(d, plan):
    cells = {c["name"]: c for c in d["cells"]}
    for k, n in plan.items():
        name, pin = k.split("/")
        target = cells[name]["pins"]
        for i in range(n):
            tag = f"balance_{name}_{pin}_{i}"
            d["cells"].append(dict(name=tag, type="clkdlybuf4s25_1",
                                   pins={"A": target[pin], "X": tag + "_q"}))
            target[pin] = tag + "_q"
