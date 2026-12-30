"""Run SKY130 decks with shared model cards and verify complete transients."""

import math
import os
import subprocess

import measure


def simulate(name, deck, nodes, case):
    root = measure.BUILD
    data, inp, log = [root/f'{name}.{ext}' for ext in ('dat', 'sp', 'log')]
    data.unlink(missing_ok=True)
    inp.write_text(deck)
    subprocess.run(['ngspice', '-n', '-b', inp.name, '-o', log.name], cwd=root, check=True,
                   stdout=subprocess.DEVNULL,
                   env={**os.environ, 'OPENBLAS_NUM_THREADS': '1', 'OMP_NUM_THREADS': '1'})
    return read(name, deck, nodes, case)


def read(name, deck, nodes, case):
    root = measure.BUILD
    data, inp, log = [root/f'{name}.{ext}' for ext in ('dat', 'sp', 'log')]
    if inp.read_text() != deck:
        raise ValueError(f'stale deck {inp}')
    if any(s in log.read_text().lower() for s in ('error', 'warning', 'aborted')):
        raise RuntimeError(f'check {log}')
    time, traces = [], {node: [] for node in nodes}
    with data.open() as stream:
        for line in stream:
            t, *values = map(float, line.split())
            if not math.isfinite(t) or not all(map(math.isfinite, values)):
                raise ValueError(f'nonfinite sample in {data}')
            time.append(t*1e12)
            for trace, value in zip(traces.values(), values, strict=True):
                trace.append(value/case['supply_v'])
    if not time or abs(time[-1]-case['stop_ps']) > .001:
        raise ValueError(f'truncated transient in {data}')
    roots = measure.events(time, traces['clk'], len(case['root_ps']))
    if ([p['rise_ps'] for p in roots] != case['root_ps']
            or [p['width_ps'] for p in roots] != case['root_width_ps']):
        raise ValueError('wrong clock edges')
    case['pulses'] = measure.rows(time, traces, case, 'f')
    return time, traces, case
