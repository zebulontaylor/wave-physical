"""Retain the twelve-tap tree and source schedule while changing the later inverters."""

from hashlib import sha256
import json
import subprocess

import fused
import measure
from pulses.sizing import tapered
from tile.shared import stage
from variants import simulate


DEPTH = fused.DEPTH
PERIODS = fused.PERIODS


def build(corner):
    original, deck, nodes, case = fused.build(corner)
    if deck.count(tapered(DEPTH)) != 1:
        raise ValueError('unexpected reference chain')
    name = f'{corner}_keeper'
    deck = deck.replace(original, name)
    deck = deck.replace(tapered(DEPTH), tapered(DEPTH, wn=1.15))
    case.update(wn_um=1.15, deck_sha256=sha256(deck.encode()).hexdigest())
    return name, deck, nodes, case


def run(corner, runner=simulate):
    time, traces, case = runner(*build(corner))
    case['leaves'] = measure.rows(time, traces, case, 'pin')
    up, down = measure.edges(time, traces['pin0'], len(case['root_ps']), .5)
    case['launch_peak_vdd'] = [round(max(traces['pin0'][i:j]), 6)
                               for (i, _), (j, _) in zip(up, down, strict=True)]
    return case


def sources():
    script = measure.HERE/'keeper.py'
    return fused.sources() | {'pulses/keeper.py': sha256(script.read_bytes()).hexdigest()}


if __name__ == '__main__':
    measure.sweep.fetch_models()
    version = subprocess.check_output(['ngspice', '-v'], text=True)
    result = dict(revision=measure.sweep.REV, source_sha256=sources(), tapered={},
                  ngspice=next(x.split()[1] for x in version.splitlines() if 'ngspice-' in x))
    output = measure.BUILD/'keeper.json'
    for corner in ('ff', 'tt', 'ss'):
        stage(measure.BUILD/corner, corner)
        result['tapered'][corner] = run(corner)
        if result['source_sha256'] != sources():
            raise RuntimeError('inputs changed during simulation')
        temp = output.with_suffix('.tmp')
        temp.write_text(json.dumps(result, indent=2, allow_nan=False)+'\n')
        temp.replace(output)
        print('Measured', corner, flush=True)
