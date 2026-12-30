"""Drive the 14-level arithmetic graph through 15 loaded timing taps."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import subprocess

import measure
from pulses.sizing import tapered
from tile.shared import stage
from tree.tree import distribute
from variants import simulate

PERIODS = {'tt': 850, 'ff': 600, 'ss': 2600}
DEPTH = 15


def build(corner):
    supply, temp, _ = measure.PVT[corner]
    period = PERIODS[corner]
    roots = [300+i*period for i in range(4)]
    widths = [period//2]*4
    step = {'tt': 4, 'ff': 3, 'ss': 9}[corner]
    stop = roots[-1]+3*period+1.375
    name = f'{corner}_fanout'
    lines = [f'SKY130 pulse chain {name}', '.option scale=1u klu', f'.temp {temp}',
             '.param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0',
             f'.include "{corner}/models.spice"', f'.include "{corner}/and.spice"',
             '.include "../../../surfing/pulses/chain.spice"', f'Vdd vdd 0 {supply}',
             *measure.clock(roots, widths, supply), tapered(DEPTH)]
    nodes = ['clk'] + [f'f{j}' for j in range(DEPTH)]
    for j in range(DEPTH):
        branch, _ = distribute(f'f{j}', f'tree{j}_', [f'pin{j}'], capacity=64)
        lines += [branch, f'Cpin{j} pin{j} 0 3f']
        nodes.append(f'pin{j}')
    vectors = ' '.join(f'v({node})' for node in nodes)
    lines += ['.control', 'set num_threads=1', 'set wr_singlescale', 'set numdgt=12',
              f'tran {step}p {stop}p 0 {step}p', f'wrdata {name}.dat {vectors}',
              'quit', '.endc', '.end', '']
    deck = '\n'.join(lines)
    case = dict(corner=corner, period_ps=period, supply_v=supply, temperature_c=temp,
                step_ps=step, root_ps=roots, root_width_ps=widths, depth=DEPTH,
                stop_ps=stop, deck_sha256=sha256(deck.encode()).hexdigest())
    return name, deck, nodes, case


def run(corner):
    time, traces, case = simulate(*build(corner))
    case['leaves'] = measure.rows(time, traces, case, 'pin')
    rises, falls = measure.edges(time, traces['pin0'], len(case['root_ps']), .5)
    case['launch_peak_vdd'] = [round(max(traces['pin0'][i:j]), 6)
                               for (i, _), (j, _) in zip(rises, falls, strict=True)]
    print('Measured', corner, flush=True)
    return case


def sources():
    files = ('tile/shared.py', 'pulses/fanout.py', 'pulses/variants.py')
    return measure.sources('sizing') | {f: sha256((measure.SURF/f).read_bytes()).hexdigest()
                                       for f in files}


if __name__ == '__main__':
    measure.sweep.fetch_models()
    for c in PERIODS:
        stage(measure.BUILD/c, c)
    version = subprocess.check_output(['ngspice', '-v'], text=True)
    result = dict(revision=measure.sweep.REV, source_sha256=sources(),
                  ngspice=next(x.split()[1] for x in version.splitlines() if 'ngspice-' in x))
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = {c: pool.submit(run, c) for c in PERIODS}
        result['tapered'] = {c: job.result() for c, job in jobs.items()}
    if result['source_sha256'] != sources():
        raise RuntimeError('inputs changed during simulation')
    output = measure.BUILD/'fanout.json'
    output.write_text(json.dumps(result, indent=2, allow_nan=False)+'\n')
    print(output)
