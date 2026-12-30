"""Measure the sxor3 with cross-coupled keepers using the phase and width grid of the dual-rail cells."""

from argparse import ArgumentParser
from bisect import bisect_left
from hashlib import sha256
from itertools import groupby
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.cells import characterize as cells
from surfing.fused import run as bench
from surfing.tile import run

BUILD = bench.BUILD / 'keeper'


def deck(corner, load, tests):
    c = cells.CORNERS[corner]
    slot, offset = 7*c.width, 3*c.width
    times = [slot*i + offset for i in range(len(tests))]
    pins = [p for k in 'abc' for p in bench.rails(k)]
    pulses = {p:[] for p in [*pins, 'fast']}
    for t, trial in zip(times, tests, strict=True):
        for j, bit in enumerate(trial.bits):
            pin = pins[2*j + (bit == '0')]
            pulses[pin].append((t - (trial.skew if j == trial.early else 0), trial.width))
        if trial.phase is not None:
            pulses['fast'].append((t-trial.phase, c.fast))
    stop = slot*len(tests)+1
    lines = ['SKY130 parity phase and pulse width', '.option scale=1u klu', f'.temp {c.temp}',
             '.param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0',
             '.include "models.spice"', '.include "and.spice"', '.include "dual.spice"',
             '.include "keeper.spice"', f'Vdd vdd 0 {c.volts}',
             *(cells.source(pin, seq, c) for pin, seq in pulses.items()),
             'Xdut at af bt bf ct cf fast yt yf vdd sxor3',
             f'Ct yt 0 {load}f', f'Cf yf 0 {load}f', '.control', 'set num_threads=1',
             f'tran {c.step}p {stop}p 0 {c.step}p',
             'write trace.raw v(yt) v(yf) v(xdut.gt) v(xdut.gf) v(xdut.xt.pre) v(xdut.xf.pre)',
             'quit', '.endc', '.end', '']
    return '\n'.join(lines), times, slot, stop


def stimuli(c):
    """Use the two-input phase grid and advance each of the three inputs in turn."""
    for word in range(8):
        bits = f'{word:03b}'
        yield cells.Trial(bits, 'prime', None, c.width)
        yield cells.Trial(bits, 'off', None, c.width)
        for pct in cells.PHASE_PCT:
            yield cells.Trial(bits, 'phase', round(pct*c.fast/100), c.width)
        phase = -round(c.width/6)
        for early in range(3):
            for j in range(1, 11):
                yield cells.Trial(bits, 'overlap', phase, c.width, early, round(j*c.width/10))
        for pct in (50, 75, 100, 125, 150, 200, 250):
            yield cells.Trial(bits, 'width', phase, round(c.width*pct/100))


def simulate(corner, fanout, read=False):
    c = cells.CORNERS[corner]
    load = 1 + 5*fanout
    tests = list(stimuli(c))
    dest = BUILD / f'lut_{corner}_{load}'
    body, times, slot, stop = deck(corner, load, tests)
    inputs = {'run.sp':body, 'keeper.spice':(HERE/'keeper.spice').read_text(),
              'dual.spice':(bench.SURF/'cells/dual.spice').read_text()}
    if read:
        if any((dest/p).read_text() != text for p,text in inputs.items()):
            raise ValueError(f'stale deck at {dest}')
    else:
        run.stage(dest, corner)
        for name,text in inputs.items():
            (dest/name).write_text(text)
        run.simulate(dest)
    time, data = bench.read_raw(dest/'trace.raw', stop)
    samples = [data[p] for p in ['yt', 'yf', 'xdut.gt', 'xdut.gf', 'xdut.xt.pre', 'xdut.xf.pre']]
    values = []
    for i, (test, t) in enumerate(zip(tests, times, strict=True)):
        lo, hi = bisect_left(time, i*slot), bisect_left(time, (i+1)*slot)
        rows = [[time[j]*1e-12, *(a[j] for a in samples)] for j in range(lo, hi)]
        values.append(cells.measure(rows, test.bits.count('1') % 2, t, c))
    rows = []
    for bits, batch in groupby(zip(tests, values, strict=True), key=lambda x:x[0].bits):
        batch = list(batch)
        phases = [(test.phase, v) for test, v in batch if test.kind == 'phase']
        failures = [vars(test) for test, v in batch
                    if test.kind in ('prime', 'off', 'phase') and v is None]
        cell = dict(op='sxor3', pattern=bits, fanout=fanout, load_ff=load)
        if failures:
            cell['failures'] = failures
        else:
            off = next(v for test, v in batch if test.kind == 'off')
            width = [(test.width, bool(v)) for test, v in batch if test.kind == 'width']
            required = []
            for early in range(3):
                minimum = c.width
                for test, v in batch:
                    if test.kind == 'overlap' and test.early == early:
                        if v is None:
                            break
                        minimum = test.width - test.skew
                required.append(minimum)
            cell.update(phase_ps=[t for t, _ in phases], delay_ps=[v[0] for _,v in phases],
                        width_ps=[v[1] for _,v in phases], width_test_ps=[w for w,_ in width],
                        width_pass=[p for _,p in width], unassisted_ps=off[0],
                        unassisted_width_ps=off[1], recovery_ps=max(v[2] for _,v in phases),
                        wrong_peak_fraction=max(v[3] for _,v in phases),
                        min_overlap_ps=max(required))
        rows.append(cell)
    return rows, sha256(body.encode()).hexdigest()


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--corner', choices=cells.CORNERS, action='append')
    parser.add_argument('--read', action='store_true', help='check staged decks and remeasure traces')
    args = parser.parse_args()
    run.sweep.fetch_models()
    version = subprocess.check_output(['ngspice', '-v'], text=True)
    failed = False
    for corner in args.corner or cells.CORNERS:
        c = cells.CORNERS[corner]
        sources = ['keeper.spice', 'lut.py', '../and.spice', '../cells/dual.spice',
                   '../cells/characterize.py', '../models.sha256', '../tile/shared.py']
        result = dict(circuit='keeper', corner=corner, supply_v=c.volts, temperature_c=c.temp,
                      input_width_ps=c.width, fast_width_ps=c.fast, slew_ps=c.slew, step_ps=c.step,
                      model_revision=run.sweep.REV, deck_sha256={}, cells=[],
                      simulator=next(s.split()[1] for s in version.splitlines() if 'ngspice-' in s),
                      source_sha256={'../'+p:sha256((HERE/p).read_bytes()).hexdigest() for p in sources})
        for fanout in (1, 2):
            rows, digest = simulate(corner, fanout, args.read)
            result['cells'].extend(rows)
            result['deck_sha256'][str(fanout)] = digest
            invalid = [x['pattern'] for x in rows if 'failures' in x]
            failed |= bool(invalid)
            print(corner, fanout, 'invalid profiles', invalid, flush=True)
        (BUILD / f'{corner}.json').write_text(json.dumps(result, indent=2)+'\n')
    if failed:
        raise SystemExit('invalid parity timing profile')


if __name__ == '__main__':
    main()
