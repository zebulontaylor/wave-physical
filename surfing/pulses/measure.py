"""Run a root-driven SKY130 timing chain and a skewed dual-rail data path."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
SURF = HERE.parent
sys.path.insert(0, str(SURF))
import sweep
from pulses.chain import spine
from pulses.sizing import tapered
from tree.tree import distribute

BUILD = sweep.BUILD / 'pulses'
PVT = {'tt': (1.8, 25, 1000), 'ff': (1.95, -40, 700), 'ss': (1.4, -40, 3000)}
DEPTH = 32
RELAYS = 16
BITS = '010110'
TIMING = ('nominal', 'short', 'early', 'late')
SIZING = ('faster', 'tapered')
TRACKING = ('assisted', 'control')
REPORTS = {'results': TIMING, 'sizing': SIZING, 'tracking': TRACKING}
TRIALS = TIMING + SIZING + TRACKING


def perturb(mv):
    """Adjust both devices of each inverter in the first half of the ladder."""
    commands = []
    values = []
    if mv:
        for j in range(DEPTH//2):
            for inv in [f'xfneg{j}', f'xfclk{j+1}']:
                for channel, shift in [('n', mv), ('p', -mv)]:
                    device = f'm.{inv}.x{channel}.xfet.msky130_fd_pr__{channel}fet_01v8'
                    param = f'@{device}[delvto]'
                    commands += [f'alter {param} = {shift/1000}', f'print {param}']
                    values.append(shift/1000)
    return commands, values


def clock(roots, widths, supply):
    lines = ['Vclk clk 0 PWL(0 0']
    for r, w in zip(roots, widths, strict=True):
        lines.append(f'+ {r-15}p 0 {r+15}p {supply} {r+w-15}p {supply} {r+w+15}p 0')
    lines[-1] += ')'
    return lines


def relays(supply, period, assisted):
    """The extra 20 fF on the true rail creates launch skew before the first relay."""
    lines = ['Vd d 0 PWL(0 0']
    for i in range(1, len(BITS)):
        a, b = map(int, BITS[i-1:i+1])
        if a != b:
            t = 300 + (i-0.25)*period
            lines.append(f'+ {t-15}p {a*supply} {t+15}p {b*supply}')
    lines[-1] += ')'
    lines += ['Xtx d f0 t0 b0 vdd surf_tx', 'Cl0 f0 0 10f', 'Ct0 t0 0 21f', 'Cb0 b0 0 1f']
    for j in range(1, RELAYS+1):
        fast = f'f{j}' if assisted else '0'
        cap = 7 if j < RELAYS else 12
        lines += [f'Xl{j} t{j-1} b{j-1} {fast} t{j} b{j} vdd sbuf',
                  f'Cl{j} f{j} 0 {15 if assisted else 20}f',
                  f'Ct{j} t{j} 0 {cap}f', f'Cb{j} b{j} 0 {cap}f']
    lines.append(f'Cl{RELAYS+1} f{RELAYS+1} 0 20f')
    return lines


def build(corner, trial):
    supply, temp, period = PVT[corner]
    if trial not in TRIALS:
        raise ValueError(trial)
    data = trial in TRACKING
    tree = trial == 'short' or trial in SIZING
    depth = RELAYS+2 if data else RELAYS+1 if tree else DEPTH
    shift = {'early': -25, 'late': 25}.get(trial, 0)
    count = len(BITS) if data else 4
    jitter = [0, 20, -20, 0] if shift else [0]*count
    duties = [40, 60, 40, 60] if shift else [50]*count
    roots = [300+i*period+delta for i, delta in enumerate(jitter)]
    widths = [d*period//100 for d in duties]
    step = 2 if trial == 'nominal' else {'tt': 4, 'ff': 3, 'ss': 9}[corner]
    # Keep the stop time between source breakpoints to avoid a zero-length final step.
    stop = roots[-1] + 4*period + 1.375
    name = f'{corner}_{trial}'
    lines = [f'SKY130 pulse chain {name}', '.option scale=1u', f'.temp {temp}',
             '.param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0',
             '.include "../models/lod.spice"']
    for lib in (corner, 'mismatch'):
        for channel in 'np':
            lines.append(f'.include "../models/sky130_fd_pr__{channel}fet_01v8__{lib}.corner.spice"')
    files = ['and.spice', 'pulses/chain.spice']
    if data:
        files += ['cells/dual.spice', 'io/io.spice']
    lines += [f'.include "../../../surfing/{f}"' for f in files]
    lines.append(f'Vdd vdd 0 {supply}')
    lines += clock(roots, widths, supply)
    generator = tapered if trial == 'tapered' else spine
    lines.append(generator(depth, short=data or tree, wn=.95 if trial in SIZING else .8))
    nodes = ['clk'] + [f'f{j}' for j in range(depth)]
    if data:
        lines += relays(supply, period, trial == 'assisted')
        nodes += [f'{rail}{j}' for j in range(RELAYS+1) for rail in 'tb']
    elif tree:
        # One explicit pin wire and 63 equivalent capacitor loads per tap.
        for j in range(depth):
            branch, _ = distribute(f'f{j}', f'tree{j}_', [f'pin{j}'], capacity=64)
            lines += [branch, f'Cpin{j} pin{j} 0 3f']
            nodes.append(f'pin{j}')
    else:
        lines += [f'Cl{j} f{j} 0 20f' for j in range(depth)]
    commands, overrides = perturb(shift)
    vectors = ' '.join(f'v({node})' for node in nodes)
    lines += ['.control', 'set num_threads=1', 'set wr_singlescale', 'set numdgt=12',
              *commands, f'tran {step}p {stop}p 0 {step}p', f'wrdata {name}.dat {vectors}',
              'quit', '.endc', '.end', '']
    deck = '\n'.join(lines)
    case = dict(corner=corner, period_ps=period, supply_v=supply, temperature_c=temp,
                step_ps=step, root_ps=roots, root_width_ps=widths, shift_mv=shift, depth=depth,
                stop_ps=stop, deck_sha256=sha256(deck.encode()).hexdigest())
    return deck, nodes, case, overrides


def run(corner, trial):
    deck, *_ = build(corner, trial)
    name = f'{corner}_{trial}'
    sp, log, dat = [BUILD / f'{name}.{ext}' for ext in ('sp', 'log', 'dat')]
    sp.write_text(deck)
    dat.unlink(missing_ok=True)
    subprocess.run(['ngspice', '-n', '-b', sp.name, '-o', log.name], cwd=BUILD,
                   check=True, stdout=subprocess.DEVNULL,
                   env={**os.environ, 'OPENBLAS_NUM_THREADS': '1', 'OMP_NUM_THREADS': '1'})
    result = measure(corner, trial)
    print('Measured', name, flush=True)
    return result


def read(corner, trial):
    """Recheck diagnostics and the exact deck before consuming a saved transient."""
    deck, nodes, case, overrides = build(corner, trial)
    stem = BUILD / f'{corner}_{trial}'
    if deck != stem.with_suffix('.sp').read_text():
        raise ValueError(f'stale deck for {stem}')
    diagnostics = stem.with_suffix('.log').read_text().lower()
    if any(word in diagnostics for word in ('warning', 'error', 'aborted')):
        raise RuntimeError(f'check {stem}.log')
    applied = [float(line.split()[-1]) for line in diagnostics.splitlines() if '[delvto]' in line]
    if overrides != applied:
        raise ValueError(f'wrong threshold shifts in {stem}.log')
    time = []
    traces = {n: [] for n in nodes}
    with stem.with_suffix('.dat').open() as data:
        for line in data:
            t, *values = map(float, line.split())
            if not math.isfinite(t) or not all(map(math.isfinite, values)):
                raise ValueError(f'nonfinite sample in {stem}.dat')
            time.append(1e12*t)
            for trace, value in zip(traces.values(), values, strict=True):
                trace.append(value/case['supply_v'])
    if not time or abs(time[-1] - case['stop_ps']) > 0.001:
        raise ValueError(f'truncated transient in {stem}.dat')
    return time, traces, case


def edges(time, samples, expected, level):
    rising, falling = [], []
    for i in range(1, len(time)):
        a, b = samples[i-1], samples[i]
        if (a < level) != (b < level):
            stamp = time[i-1] + (level-a)*(time[i]-time[i-1])/(b-a)
            (rising if a < level else falling).append((i, stamp))
    if samples[0] >= level or len(rising) != expected or len(falling) != expected:
        raise ValueError(f'expected {expected} pulses at {level}, got {len(rising)} rises, '
                         f'{len(falling)} falls')
    return rising, falling


def events(time, samples, expected, slew=True):
    """Reject runt pulses and incomplete resets before assigning launch indices."""
    rising, falling = edges(time, samples, expected, .5)
    if slew:
        low, _ = edges(time, samples, expected, .2)
        high, _ = edges(time, samples, expected, .8)
    pulses = []
    start = 0
    for n, ((i, r), (j, f)) in enumerate(zip(rising, falling)):
        if min(samples[start:i]) > .1 or max(samples[i:j]) < .9:
            raise ValueError(f'runt pulse or incomplete recovery at {r:g} ps')
        pulse = {'rise_ps': round(r, 3), 'width_ps': round(f-r, 3)}
        if slew:
            pulse['slew_ps'] = round(high[n][1] - low[n][1], 3)
        pulses.append(pulse)
        start = j
    if samples[-1] > .1:
        raise ValueError('incomplete final reset')
    return pulses


def rows(time, traces, case, prefix):
    """Transpose the SPICE vectors into rows indexed by launch."""
    depth, roots = case['depth'], case['root_ps']
    period = case['period_ps']
    taps = [events(time, traces[f'{prefix}{j}'], len(roots)) for j in range(depth)]
    pulses = []
    for root, row in zip(roots, zip(*taps, strict=True), strict=True):
        last = root
        for pulse in row:
            if not 0 < pulse['rise_ps']-last < period/2:
                raise ValueError(f'lost launch at {last} ps')
            last = pulse['rise_ps']
        pulses.append({key: [p[key] for p in row] for key in row[0]})
    return pulses


def datapath(time, traces, case):
    phases, widths, arrivals = [], [], []
    for j in range(RELAYS+1):
        observed = []
        for rail, bit in [('t', '1'), ('b', '0')]:
            pulses = events(time, traces[f'{rail}{j}'], BITS.count(bit), slew=False)
            observed.extend((p['rise_ps'], p['width_ps'], bit) for p in pulses)
        r, w, bits = zip(*sorted(observed))
        if ''.join(bits) != BITS or any(a+width >= b for a, width, b in zip(r, w, r[1:])):
            raise ValueError(f'wrong rail order or overlap at stage {j}')
        previous = arrivals[-1] if j else case['root_ps']
        if any(not 0 < b-a < case['period_ps']/2 for a, b in zip(previous, r, strict=True)):
            raise ValueError(f'launch mismatch at stage {j}')
        arrivals.append(list(r))
        widths.append(list(w))
        phases.append([round(t - row['rise_ps'][j+1], 3)
                       for t, row in zip(r, case['pulses'], strict=True)])
    return dict(bits=BITS, rise_ps=arrivals, width_ps=widths, phase_ps=phases)


def measure(corner, trial):
    time, traces, case = read(corner, trial)
    roots = events(time, traces['clk'], len(case['root_ps']))
    if ([p['rise_ps'] for p in roots] != case['root_ps']
            or [p['width_ps'] for p in roots] != case['root_width_ps']):
        raise ValueError('root waveform differs from the stimulus')
    case['pulses'] = rows(time, traces, case, 'f')
    if 'pin0' in traces:
        pin = traces['pin0']
        rises, falls = edges(time, pin, len(roots), .5)
        peaks = [max(pin[i:j]) for (i, _), (j, _) in zip(rises, falls, strict=True)]
        case['launch_peak_vdd'] = [round(v, 6) for v in peaks]
        if min(peaks) < .9:
            case['rejected'] = 'launch peak below 90% of supply'
            return case
        case['leaves'] = rows(time, traces, case, 'pin')
    if 't0' in traces:
        case['data'] = datapath(time, traces, case)
    return case


def sources(report):
    # The complete generated tree fragment is bound by each deck digest.
    files = ['and.spice', 'sweep.py', 'models.sha256',
             'pulses/chain.spice', 'pulses/chain.py', 'pulses/measure.py']
    if report == 'tracking':
        files += ['cells/dual.spice', 'io/io.spice']
    if report == 'sizing':
        files += ['pulses/sizing.py']
    return {f: sha256((SURF/f).read_bytes()).hexdigest() for f in files}


def archive(report, jobs, inputs):
    version = subprocess.check_output(['ngspice', '-v'], text=True)
    result = dict(revision=sweep.REV, source_sha256=inputs,
                  ngspice=next(x.split()[1] for x in version.splitlines() if 'ngspice-' in x))
    for t in REPORTS[report]:
        result[t] = {c: jobs[t, c].result() for c in PVT}
    if inputs != sources(report):
        raise RuntimeError('circuit or measurement code changed during simulation')
    output = BUILD / f'{report}.json'
    output.write_text(json.dumps(result, allow_nan=False, indent=2) + '\n')
    print(output)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--jobs', type=int, default=1, choices=(1, 2))
    args = parser.parse_args()
    sweep.fetch_models()
    BUILD.mkdir(exist_ok=True)
    inputs = {key: sources(key) for key in REPORTS}
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        jobs = {(t, c): pool.submit(run, c, t) for t in TRIALS for c in PVT}
        for key in REPORTS:
            archive(key, jobs, inputs[key])


if __name__ == '__main__':
    main()
