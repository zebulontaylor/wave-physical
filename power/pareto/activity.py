"""Use the same activity counters for two compact tiles with up to four stages."""

from power.activity import instrument as instrument_stream


def instrument(bench_text, cells, info):
    if not 1 <= info["depth"]["nominal"] <= 4:
        raise ValueError("power observation supports at most four cycles")
    # Observe results 1..9994. Even at K=4 the last input change is word 9999.
    source = instrument_stream(bench_text, cells, info)
    for old, new in (("repeat (3) @(posedge capture_clk[0]);",
                      "repeat (latency + 1) @(posedge capture_clk[0]);"),
                     ("#((Words - 4) * period_ps);", "#((Words - 6) * period_ps);")):
        if source.count(old) != 1:
            raise ValueError("unexpected power observation window")
        source = source.replace(old, new)
    return source
