"""Rebuild timing and tracking tables, retaining the failed slow-corner control."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import subprocess

import loading
import measure
from tile.shared import stage
import variants


def control_failure(time, traces, case):
    """Record actual pulse counts after the first runt, without assigning word IDs."""
    rails = []
    for j in range(measure.RELAYS+1):
        pair = {}
        for rail in ('t', 'b'):
            trace = traces[f'{rail}{j}']
            n = sum(a < .5 <= b for a, b in zip(trace, trace[1:]))
            rising, falling = measure.edges(time, trace, n, .5)
            pair[rail] = {
                'rise_ps': [round(t, 3) for _, t in rising],
                'peak_vdd': [round(max(trace[i:k]), 6)
                             for (i, _), (k, _) in zip(rising, falling, strict=True)],
                'max_vdd': round(max(trace), 6),
            }
        rails.append(pair)
    if all(len(row[pin]['rise_ps']) == measure.BITS.count(bit)
           and min(row[pin]['peak_vdd']) >= .9
           for row in rails for pin, bit in [('t', '1'), ('b', '0')]):
        raise ValueError('expected an observed runt or missing event in the rejected control')
    case['rejected'] = 'runt or missing data pulse'
    case['rail_diagnostics'] = rails
    return case


def connected(corner, trial, light, saved):
    if light:
        runner = variants.read if saved else variants.simulate
        time, traces, case = runner(*loading.build(corner, trial))
    else:
        if not saved:
            try:
                return measure.run(corner, trial)
            except ValueError:
                if (corner, trial) != ('ss', 'control'):
                    raise
        time, traces, case = measure.read(corner, trial)
        roots = measure.events(time, traces['clk'], len(case['root_ps']))
        if ([p['rise_ps'] for p in roots] != case['root_ps']
                or [p['width_ps'] for p in roots] != case['root_width_ps']):
            raise ValueError('wrong clock edges')
        case['pulses'] = measure.rows(time, traces, case, 'f')
    try:
        case['data'] = measure.datapath(time, traces, case)
    except ValueError:
        if (corner, trial) != ('ss', 'control'):
            raise
        return control_failure(time, traces, case)
    return case


def sources(light):
    inputs = loading.sources() if light else measure.sources('tracking')
    return inputs | {'pulses/rebuild.py': sha256(Path(__file__).read_bytes()).hexdigest()}


def tracking(light, pool, saved=False):
    version = subprocess.check_output(['ngspice', '-v'], text=True)
    report = dict(revision=measure.sweep.REV, source_sha256=sources(light),
                  ngspice=next(x.split()[1] for x in version.splitlines() if 'ngspice-' in x))
    jobs = {(t, c): pool.submit(connected, c, t, light, saved)
            for t in measure.TRACKING for c in measure.PVT}
    for t in measure.TRACKING:
        report[t] = {c: jobs[t, c].result() for c in measure.PVT}
    if report['source_sha256'] != sources(light):
        raise RuntimeError('inputs changed during simulation')
    dest = measure.BUILD/('loading.json' if light else 'tracking.json')
    dest.write_text(json.dumps(report, indent=2, allow_nan=False)+'\n')
    print(dest)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--jobs', type=int, choices=(1, 2), default=1)
    args = parser.parse_args()
    measure.sweep.fetch_models()
    measure.BUILD.mkdir(exist_ok=True)
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        for name in ('results', 'sizing'):
            inputs = measure.sources(name)
            jobs = {(t, c): pool.submit(measure.run, c, t)
                    for t in measure.REPORTS[name] for c in measure.PVT}
            measure.archive(name, jobs, inputs)
        tracking(False, pool)
        for corner in measure.PVT:
            stage(measure.BUILD/corner, corner)
        tracking(True, pool)


if __name__ == '__main__':
    main()
