"""Drive the routed two-tap monitor at fixed SKY130 process, voltage and temperature."""

import argparse
from bisect import bisect_left, bisect_right
from collections import Counter
import csv
from io import StringIO
import json
from pathlib import Path
import re
import sys
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from sensor import check
from surfing.reference import hd
from surfing.tile import run, trace

HERE = Path(__file__).resolve().parent
BUILD = ROOT / 'build/pvt/analog'
ROUTE = ROOT / 'build/sensor/monitor1/route/delay_sensor_wave'
ARCHIVE = ROOT / 'sensor/results.json'
INV_SHA = '1099e3641c46d241852db47974540b3ad161e20e01b74f2fd5cc152627011909'
PERIOD = check.REFERENCE_PS
HOLD = check.HOLD_CYCLES
STOP = 3 * HOLD * PERIOD
POWER = dict(VGND='0', VNB='0', VPB='vdd', VPWR='vdd')


def stage(dest, process):
    ports = hd.stage(dest, process)
    # The tile has no inv_1. Stage this cell from the same HD revision.
    path = dest / (hd.PREFIX + 'inv_1.spice')
    if not path.exists():
        with urlopen(f'{hd.HD}/cells/inv/{path.name}', timeout=30) as response:
            path.write_bytes(response.read())
    if hd.digest(path) != INV_SHA:
        raise ValueError('unexpected inv_1 model')
    geometry = json.loads((hd.HERE.parent / 'area/hd.json').read_text())
    old = hd.CACHE
    try:
        hd.CACHE = dest
        ports['inv_1'], cell = hd.translate('inv_1', geometry['cells']['inv_1'])
    finally:
        hd.CACHE = old
    with (dest / 'hd.spice').open('a') as f:
        f.write(cell)
    return ports


def circuit(ports):
    hashes = json.loads(ARCHIVE.read_text())['sha256']
    for name in ('routed.v', 'routed.spef'):
        if hd.digest(ROUTE / name) != hashes[name]:
            raise ValueError(f'{name} differs from the archived monitor')
    design = (ROUTE / 'routed.v').read_text()
    spef = (ROUTE / 'routed.spef').read_text()
    if '*C_UNIT 1 PF' not in spef or '"PIN_CAP NONE"' not in spef:
        raise ValueError('need pF SPEF without pin capacitances')
    mapping = dict(re.findall(r'^\*(\d+) (\S+)$', spef, re.M))
    caps = {mapping[n]: float(c) for n, c in re.findall(r'^\*D_NET \*(\d+) (\S+)$', spef, re.M)}
    def signal(net):
        return net.replace('[', '').replace(']', '')
    lines = []
    nets, counts = set(), Counter()
    for kind, name, body in re.findall(hd.PREFIX + r'(\w+) (\w+) \(([^;]*)\);', design):
        pins = dict(re.findall(r'\.(\w+)\((\S+?)\)', body))
        counts[kind] += 1
        nets.update(pins.values())
        if name == 'clkload0':
            pins['X'] = 'dummy'
        pins.update(POWER)
        if pins.keys() != set(ports[kind]):
            raise ValueError(f'missing pin on {name}')
        args = ' '.join(signal(pins[p]) for p in ports[kind])
        lines.append(f'X{name} {args} {kind}')
    if counts != dict(clkbuf_4=4, inv_1=4, dlygate4sd3_1=21, dfxtp_1=3) or nets != caps.keys():
        raise ValueError('unexpected HD inventory or SPEF coverage')
    for i, (net, cap) in enumerate(caps.items()):
        if cap:
            lines.append(f'Cwire{i} {signal(net)} 0 {cap}p')
    return lines


def deck(lines, temp, mv, step):
    supply = mv / 1000
    # A full low, high and low dwell. Drive each probe halfway before launch.
    return '\n'.join(['Routed delay sensor', '.option scale=1u klu', f'.temp {temp}',
        '.param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0',
        '.include "../models.spice"', '.include "../hd.spice"', f'Vdd vdd 0 {supply}',
        f'Vclk clk 0 PULSE(0 {supply} 450p 100p 100p 4900p 10000p)',
        f'Vprobe probe 0 PULSE(0 {supply} 75450p 100p 100p 79900p 400000p)',
        *lines, 'Cout0 taps0 0 3f', 'Cout1 taps1 0 3f',
        '.save v(clk) v(clknet_1_0__leaf_clk) v(clknet_1_1__leaf_clk) v(line0)',
        '.save v(line8) v(line25) v(taps0) v(taps1)',
        '.control', 'set num_threads=1', f'tran {step}p {STOP}p 0 {step}p',
        'write trace.raw all', 'rusage all', 'quit', '.endc', '.end', ''])


def read_bit(time, values, at, supply):
    """Both samples bracketing the controller's rising edge must be at a rail."""
    index = bisect_left(time, at)
    if not 0 < index < len(time):
        raise ValueError('unbracketed Q sample')
    a, b = values[index - 1:index + 1]
    if max(a, b) <= .1 * supply:
        return '0'
    if min(a, b) >= .9 * supply:
        return '1'
    return 'X'


def decision(rise_first, fall_first, rise_fifth, fall_fifth):
    """Mirror wave_clock.classify, complement, and the two settling checks."""
    codes = {'11': 1, '01': 2, '00': 3}
    complement = rise_first.translate(str.maketrans('01', '10'))
    for sample, expected, fault in [
            (rise_first, codes, 'order'), (rise_fifth, ('11',), 'unsettled'),
            (fall_first, (complement,), 'disagree'), (fall_fifth, ('00',), 'unsettled')]:
        if 'X' in sample:
            return 0, 'unknown'
        if sample not in expected:
            return 0, fault
    return codes[rise_first], 'request'


def summarize(events):
    timed = {}
    guard = []
    # Each bracket separates the last old capture from the first new one.
    for name, event in events.items():
        timed[name + '_ps'] = event['delay_ps']
        k = event['k']
        timed[name + '_k'] = k
        old = event['start_ps'] - event['prev_ps']
        new = event['next_ps'] - event['end_ps']
        guard += [(old - (k-1)*check.PERIOD_ERROR_PS, name, 'old'),
                  (new - k*check.PERIOD_ERROR_PS, name, 'new')]
    margin, name, side = min(guard)
    timed.update(d_guard_ps=round(margin - check.UNCERTAINTY_PS, 1), limiting=name + '_' + side)
    reads = {}
    for edge in ('rise', 'fall'):
        for j, label in ((1, 'first'), (5, 'fifth')):
            reads[f'{edge}_{label}'] = ''.join(events[tap + '_' + edge]['reads'][j-1] for tap in ('far', 'near'))
    code, status = decision(**reads)
    result = dict(**timed, **reads, clk_code=code, decision=status)
    if all('q_ready_ps' in event for event in events.values()):
        result['max_q_settle_ps'] = round(max(e['q_ready_ps']-e['next_ps'] for e in events.values()), 1)
        result['min_q_spare_ps'] = round(min(e['read_ps']-e['q_ready_ps'] for e in events.values()), 1)
    return result


def measure(path, process, temp, mv, step):
    t, v = trace.read_raw(path / 'trace.raw', STOP)
    supply = mv / 1000
    def crossings(node, fraction=.5):
        return trace.edges(t, v[node], supply * fraction)
    root = crossings('clk')['rise_ps']
    if root != [500 + PERIOD*i for i in range(HOLD*3)]:
        raise ValueError(f'unexpected root clocks {root}')
    launch = crossings('line0')
    events = {}
    for tap, index, node in [('near', 0, 'line8'), ('far', 1, 'line25')]:
        q = 'taps' + str(index)
        clk = crossings(f'clknet_1_{index}__leaf_clk')['rise_ps']
        if len(clk) != len(root) or any(not 0 < c-r < PERIOD/2 for c,r in zip(clk, root)):
            raise ValueError(f'unexpected clock at {tap}')
        if read_bit(t, v[q], root[HOLD-1], supply) != '0':
            raise ValueError(f'initial low did not settle at {tap}')
        for edge, i, start, end in [('rise', HOLD, .1, .9), ('fall', HOLD*2, .9, .1)]:
            def window(signal):
                return [x for x in signal[edge + '_ps'] if clk[i] < x < clk[i+HOLD-1]]
            launched, = window(launch)
            data, = window(crossings(node))
            changed, = window(crossings(q))
            if not launched < data < changed:
                raise ValueError(f'unordered transition on {tap} {edge}')
            # Use the outside rail crossings if a small clock disturbance
            # makes a waveform cross the 10% or 90% threshold more than once.
            first = min(window(crossings(node, start)))
            last = max(window(crossings(node, end)))
            ready = max(window(crossings(q, end)))
            reads = ''.join(read_bit(t, v[q], root[i+j+1], supply) for j in range(1, 7))
            k = bisect_right(clk, changed) - i - 1
            if not 1 <= k <= 6:
                raise ValueError(f'no Q transition in 6 clocks at {tap} {edge}')
            events[tap + '_' + edge] = dict(
                delay_ps=round(data-clk[i], 3), start_ps=round(first-clk[i], 3),
                end_ps=round(last-clk[i], 3), prev_ps=round(clk[i+k-1]-clk[i], 3),
                next_ps=round(clk[i+k]-clk[i], 3), k=k, reads=reads,
                q_ps=round(changed-clk[i], 3), q_ready_ps=round(ready-clk[i], 3),
                read_ps=round(root[i+k+1]-clk[i], 3))
    return dict(process=process, temp_c=temp, mv=mv, step_ps=step, events=events)


# Keep the three discrete process models. The first pass includes all in-range
# Liberty points, the TT voltage sweep and five temperatures at two TT voltages.
ANCHORS = [('tt', 25, 1800), ('ff', -40, 1950), ('ss', -40, 1400)]
GRID = ANCHORS + [
    ('ss', -40, 1600), ('tt', 25, 1600), ('tt', 25, 1700),
    ('tt', 25, 1400), ('tt', 25, 1950), ('tt', 100, 1800),
    ('ff', -40, 1560), ('ff', -40, 1650), ('ss', -40, 1440),
    ('ff', -40, 1760), ('ss', -40, 1760), ('ff', 100, 1650),
    ('ss', 100, 1600), ('ff', 100, 1950), ('ss', 100, 1400),
    *[('tt', temp, 1800) for temp in (-40, 0, 60)],
    *[('tt', temp, 1600) for temp in (-40, 0, 60, 100)],
    ('tt', 25, 1500), ('tt', 25, 1900),
]


def run_points(folder, points, *, stage_cells=stage):
    """Run (process, °C, mV, max step ps) tuples, sharing models by process."""
    circuits = {}
    for process, temp, mv, step in points:
        parent = folder / process
        if process not in circuits:
            circuits[process] = circuit(stage_cells(parent, process))
        path = parent / f'{temp}_{mv}_{step}'
        source = deck(circuits[process], temp, mv, step)
        print(f'{path}', flush=True)
        if not path.exists():
            path.mkdir()
            (path / 'run.sp').write_text(source)
            run.simulate(path)
        elif (path / 'run.sp').read_text() != source:
            raise ValueError(f'different stimulus in {path}')
        result = measure(path, process, temp, mv, step)
        result['deck_sha256'] = hd.digest(path / 'run.sp')
        result['trace_sha256'] = trace.payload_sha256(path / 'trace.raw')
        result['models_sha256'] = {f: hd.digest(parent / f) for f in ('models.spice','hd.spice')}
        print(summarize(result['events']), flush=True)
        (path / 'events.json').write_text(json.dumps(result, indent=2) + '\n')


# Repeat the TT anchor with a smaller maximum step to check the decision.
REFINE = [('tt', 25, 1800, 20)]


def plan():
    return [(*point, 40) for point in GRID] + REFINE


def inputs():
    hashes = json.loads(ARCHIVE.read_text())['sha256']
    files = [ARCHIVE, ROOT / 'sensor/check.py', ROOT.parent / 'wave-array/calibration/wave_clock.sv',
             *(ROOT / 'surfing' / f for f in ('models.sha256', 'area/hd.json', 'tile/shared.py',
             'tile/trace.py', 'reference/hd.py', 'reference/models.sha256'))]
    return dict(reference_ps=PERIOD, period_error_ps=check.PERIOD_ERROR_PS,
                uncertainty_ps=check.UNCERTAINTY_PS, hold_cycles=HOLD,
                route_sha256={f: hashes[f] for f in ('routed.v', 'routed.spef')},
                inputs_sha256={str(f.relative_to(ROOT.parent)): hd.digest(f) for f in files},
                inv_1_sha256=INV_SHA)


def validate(events):
    names = [tap + '_' + edge for tap in ('near', 'far') for edge in ('rise', 'fall')]
    if list(events) != names:
        raise ValueError('missing or reordered tap or direction')
    for pin, e in events.items():
        k = e['k']
        old, new = '01' if pin.endswith('rise') else '10'
        if not (type(k) is int and 1 <= k <= 6
                and e['reads'][:k-1] == old*(k-1)
                and e['reads'][k-1:k] in (new, 'X') and e['reads'][k:] == new*(6-k)):
            raise ValueError(f'inconsistent rail reads at {pin}')
        if not (0 < e['start_ps'] < e['delay_ps'] < e['end_ps'] < e['q_ready_ps']
                and e['delay_ps'] < e['q_ps'] < e['q_ready_ps']
                and (e['q_ready_ps'] < e['read_ps'] or e['reads'][k-1] == 'X')
                and e['prev_ps'] < e['next_ps'] < e['q_ps']
                and abs(e['next_ps'] - PERIOD*k) < PERIOD/2
                and abs(e['prev_ps'] - PERIOD*(k-1)) < PERIOD/2
                and PERIOD*(k+.5) < e['read_ps'] < PERIOD*(k+1)):
            raise ValueError(f'inconsistent D, clock, Q or read crossing at {pin}')


def csv_text(records):
    rows = []
    for record in records:
        validate(record['events'])
        row = {k: record[k] for k in ('process', 'temp_c', 'mv', 'step_ps')}
        rows.append(row | summarize(record['events']))
    output = StringIO()
    writer = csv.DictWriter(output, fieldnames=list(rows[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue()


def collect(folder, points):
    """Remeasure raw waveforms and verify the associated stimulus and cards."""
    records = []
    versions = set()
    for process, temp, mv, step in points:
        path = folder / process / f'{temp}_{mv}_{step}'
        log = (path / 'run.log').read_text()
        if any(word in log.lower() for word in ('warning', 'error', 'aborted')):
            raise ValueError(f'check {path}/run.log')
        versions.add(re.search(r'(ngspice-\S+) done', log)[1])
        result = measure(path, process, temp, mv, step)
        saved = json.loads((path / 'events.json').read_text())
        for key, value in {'deck_sha256': hd.digest(path / 'run.sp'),
                           'trace_sha256': trace.payload_sha256(path / 'trace.raw'),
                           'models_sha256': {f: hd.digest(path.parent / f)
                                             for f in ('models.spice', 'hd.spice')}}.items():
            if saved[key] != value:
                raise ValueError(f'{key} changed in {path}')
            result[key] = value
        records.append(result)
    version, = versions
    return dict(**inputs(), simulator=version, records=records)


def write_results(folder, results):
    records = results['records']
    (folder / 'events.json').write_text(json.dumps(results, indent=2, allow_nan=False) + '\n')
    (folder / 'results.csv').write_text(csv_text([r for r in records if r['step_ps'] == 40]))
    (folder / 'refine.csv').write_text(csv_text([r for r in records if r['step_ps'] != 40]))


def check_archive(folder=HERE):
    archive = json.loads((folder / 'events.json').read_text())
    if any(archive[k] != v for k, v in inputs().items()):
        raise ValueError('different monitor, model, controller or clock assumptions')
    records = archive['records']
    seen = [(r['process'], r['temp_c'], r['mv'], r['step_ps']) for r in records]
    if seen != plan() or len(set(seen)) != len(seen):
        raise ValueError('point list differs from sweep')
    cards = {}
    for r in records:
        checksums = r['models_sha256']
        if cards.setdefault(r['process'], checksums) != checksums:
            raise ValueError('model changed within one process')
        if not all(re.fullmatch('[0-9a-f]{64}', s)
                   for s in (checksums['models.spice'], checksums['hd.spice'],
                             r['trace_sha256'], r['deck_sha256'])):
            raise ValueError('missing input or trace checksum')
    for name, coarse in [('results.csv', True), ('refine.csv', False)]:
        rows = [r for r in records if (r['step_ps'] == 40) == coarse]
        if (folder / name).read_text() != csv_text(rows):
            raise ValueError(f'{name} differs from analog tap events')
    print(f"{len(GRID)} grid points, {len(REFINE)} finer timestep run, {archive['simulator']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    sub.add_parser('check', help='check the recorded events without ngspice')
    command = sub.add_parser('run', help='simulate the grid and its refinements')
    command.add_argument('name', help='new build directory under build/pvt/analog/')
    args = parser.parse_args()
    if args.action == 'check':
        check_archive()
        return
    if not re.fullmatch('[A-Za-z0-9_-]+', args.name):
        parser.error('invalid build name')
    folder = BUILD / args.name
    folder.mkdir(parents=True, exist_ok=False)
    run_points(folder, plan())
    write_results(folder, collect(folder, plan()))
    check_archive(folder)


if __name__ == '__main__':
    main()
