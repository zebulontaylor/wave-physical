"""Run one additional timing trajectory with an explicit width and period."""

from argparse import ArgumentParser
from hashlib import sha256
import json
import subprocess

import measure
import widths
from pulses.sizing import tapered
from tile.shared import stage
from variants import simulate


def build(network, corner, period, width):
    original, deck, nodes, case = widths.build(network, '1.15', corner)
    depth = case['depth']
    if deck.count(tapered(depth, wn=1.15)) != 1:
        raise ValueError('unexpected reference timing chain')
    name = f'{network}_{corner}_{period}_{width.replace(".", "_")}'
    deck = deck.replace(original, name)
    deck = deck.replace(tapered(depth, wn=1.15), tapered(depth, wn=float(width)))
    roots = [300+i*period for i in range(4)]
    high = [period/2]*4
    stop = roots[-1]+3*period+1.375
    before = measure.clock(case['root_ps'], case['root_width_ps'], case['supply_v'])
    after = measure.clock(roots, high, case['supply_v'])
    deck = deck.replace('\n'.join(before), '\n'.join(after))
    deck = deck.replace(f"{case['stop_ps']}p 0 ", f'{stop}p 0 ')
    case.update(root_ps=roots, root_width_ps=high, period_ps=period, stop_ps=stop,
                wn_um=float(width), deck_sha256=sha256(deck.encode()).hexdigest())
    return name, deck, nodes, case


def run(network, corner, period, width, runner=simulate):
    time, traces, case = runner(*build(network, corner, period, width))
    case['leaves'] = measure.rows(time, traces, case, 'pin')
    up, down = measure.edges(time, traces['pin0'], len(case['root_ps']), .5)
    case['launch_peak_vdd'] = [round(max(traces['pin0'][i:j]), 6)
                               for (i, _), (j, _) in zip(up, down, strict=True)]
    return case


def sources():
    script = measure.HERE / 'profile_case.py'
    return widths.sources() | {'pulses/profile_case.py': sha256(script.read_bytes()).hexdigest()}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('network', choices=widths.NETWORKS)
    parser.add_argument('corner', choices=measure.PVT)
    parser.add_argument('period', type=int)
    parser.add_argument('width', choices=('1.15', '1.25', '1.35'))
    args = parser.parse_args()
    measure.sweep.fetch_models()
    stage(measure.BUILD/args.corner, args.corner)
    version = subprocess.check_output(['ngspice', '-v'], text=True)
    result = dict(revision=measure.sweep.REV, source_sha256=sources(),
                  ngspice=next(x.split()[1] for x in version.splitlines() if 'ngspice-' in x))
    case = run(**vars(args))
    if result['source_sha256'] != sources():
        raise RuntimeError('inputs changed during simulation')
    result[args.network] = {args.width: {args.corner: case}}
    name = build(**vars(args))[0]
    dest = measure.BUILD/f'{name}.json'
    dest.write_text(json.dumps(result, indent=2, allow_nan=False)+'\n')
    print(dest, case['leaves'][0]['rise_ps'][-1])


if __name__ == '__main__':
    main()
