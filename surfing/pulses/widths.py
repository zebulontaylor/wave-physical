"""Measure fixed inverter widths for the 14- and 16-level pulse networks."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from hashlib import sha256
import json
import subprocess

import fanout
import measure
from pulses.sizing import tapered
from tile.shared import stage
from variants import simulate

WIDTHS = ('0.99', '1.05', '1.15')
NETWORKS = ('fanout', 'regular')


def build(network, width, corner):
    if width not in WIDTHS or network not in NETWORKS:
        raise ValueError((network, width))
    if network == 'fanout':
        original, deck, nodes, case = fanout.build(corner)
    else:
        original = f'{corner}_tapered'
        deck, nodes, case, _ = measure.build(corner, 'tapered')
        begin = deck.index('.include "../models/lod.spice"')
        end = deck.index('.include "../../../surfing/pulses/chain.spice"')
        models = f'.include "{corner}/models.spice"\n.include "{corner}/and.spice"\n'
        deck = (deck[:begin] + models + deck[end:]).replace('.option scale=1u', '.option scale=1u klu')
    depth = case['depth']
    if deck.count(tapered(depth)) != 1:
        raise ValueError('unexpected reference chain')
    name = f'{network}_{corner}_{width.replace(".", "_")}'
    deck = deck.replace(tapered(depth), tapered(depth, wn=float(width))).replace(original, name)
    case['deck_sha256'] = sha256(deck.encode()).hexdigest()
    case['wn_um'] = float(width)
    return name, deck, nodes, case


def run(network, width, corner):
    time, traces, case = simulate(*build(network, width, corner))
    case['leaves'] = measure.rows(time, traces, case, 'pin')
    rises, falls = measure.edges(time, traces['pin0'], len(case['root_ps']), .5)
    case['launch_peak_vdd'] = [round(max(traces['pin0'][i:j]), 6)
                               for (i, _), (j, _) in zip(rises, falls, strict=True)]
    return case


def sources():
    return fanout.sources() | {'pulses/widths.py': sha256((measure.HERE/'widths.py').read_bytes()).hexdigest()}


def main():
    measure.sweep.fetch_models()
    for c in measure.PVT:
        stage(measure.BUILD/c, c)
    version = subprocess.check_output(['ngspice', '-v'], text=True)
    result = dict(revision=measure.sweep.REV, source_sha256=sources(),
                  ngspice=next(x.split()[1] for x in version.splitlines() if 'ngspice-' in x))
    output = measure.BUILD/'widths.json'
    tmp = output.with_suffix('.tmp')
    trials = [(n, w, c) for n in NETWORKS for c in ('ff', 'tt', 'ss') for w in WIDTHS]
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = {pool.submit(run, *params): params for params in trials}
        for job in as_completed(jobs):
            network, width, corner = jobs[job]
            case = job.result()
            result.setdefault(network, {}).setdefault(width, {})[corner] = case
            if result['source_sha256'] != sources():
                raise RuntimeError('inputs changed during simulation')
            tmp.write_text(json.dumps(result, sort_keys=True, indent=2, allow_nan=False)+'\n')
            tmp.replace(output)
            print(network, width, corner, case['leaves'][0]['rise_ps'][-1], flush=True)
    print(output)


if __name__ == '__main__':
    main()
