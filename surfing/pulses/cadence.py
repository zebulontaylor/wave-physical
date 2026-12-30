"""Check the 15-tap network at shorter launch intervals with fixed 1.15 µm devices."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import subprocess

import measure
from tile.shared import stage
from variants import simulate
import widths

PERIODS = {'ff': 550, 'tt': 800, 'ss': 2300}
WIDTH = '1.15'


def build(corner):
    name, deck, nodes, case = widths.build('fanout', WIDTH, corner)
    period = PERIODS[corner]
    roots = [300+i*period for i in range(4)]
    pulse = [period//2]*4
    stop = roots[-1]+3*period+1.375
    before = measure.clock(case['root_ps'], case['root_width_ps'], case['supply_v'])
    after = measure.clock(roots, pulse, case['supply_v'])
    new = f'{corner}_cadence'
    deck = deck.replace(name, new).replace('\n'.join(before), '\n'.join(after))
    deck = deck.replace(f"{case['stop_ps']}p 0 ", f'{stop}p 0 ')
    case.update(root_ps=roots, root_width_ps=pulse, period_ps=period, stop_ps=stop,
                deck_sha256=sha256(deck.encode()).hexdigest())
    return new, deck, nodes, case


def run(corner):
    time, traces, case = simulate(*build(corner))
    case['leaves'] = measure.rows(time, traces, case, 'pin')
    up, down = measure.edges(time, traces['pin0'], len(case['root_ps']), .5)
    case['launch_peak_vdd'] = [round(max(traces['pin0'][i:j]), 6)
                               for (i, _), (j, _) in zip(up, down, strict=True)]
    return case


def sources():
    return widths.sources() | {'pulses/cadence.py': sha256((measure.HERE/'cadence.py').read_bytes()).hexdigest()}


if __name__ == '__main__':
    measure.sweep.fetch_models()
    for c in PERIODS:
        stage(measure.BUILD/c, c)
    version = subprocess.check_output(['ngspice', '-v'], text=True)
    result = dict(revision=measure.sweep.REV, source_sha256=sources(), fanout={WIDTH: {}},
                  ngspice=next(x.split()[1] for x in version.splitlines() if 'ngspice-' in x))
    output = measure.BUILD/'cadence.json'
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = {c: pool.submit(run, c) for c in PERIODS}
        for c, job in jobs.items():
            result['fanout'][WIDTH][c] = job.result()
            if result['source_sha256'] != sources():
                raise RuntimeError('inputs changed during simulation')
            temp = output.with_suffix('.tmp')
            temp.write_text(json.dumps(result, indent=2, allow_nan=False)+'\n')
            temp.replace(output)
            print('Measured', c, flush=True)
