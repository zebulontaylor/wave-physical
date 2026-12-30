"""Clock three SKY130 HD flops from a loaded, locally generated adder strobe."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import sag
from surfing.reference import hd
from surfing.reference.measure import band
from surfing.sync import check
from surfing.tile.trace import edges

LIMITS = json.loads((sag.SURF/'sync/limits.json').read_text())['tt']
BUDGET = check.budgets(sag.PERIOD, LIMITS)
TIGHT = json.loads((HERE/'clock16.json').read_text())
# Per stage, specify NMOS and PMOS widths in µm and the number of copies.
DRIVER = [(3, 4, 1), (3, 6, 2)]
TAP_FF = 10
STEP = 2


def trials():
    settings = {name.replace('on_strobe', 'capture'): dict(params, step=STEP)
                for name, params in sag.trials() if name.startswith('on_strobe')}
    for key in ('capture_both', 'capture_timing'):
        settings[key+'_fine'] = dict(settings[key], step=1)
    return settings


def driver():
    """The first stage has a stronger pull-down to extend the output high pulse."""
    lines = []
    src = 'f16'
    for i, (n, p, copies) in enumerate(DRIVER):
        out = 'ck' if i == len(DRIVER)-1 else f'cd{i}'
        for polarity, power, width in [('n', '0', n), ('p', 'vdd', p)]:
            for k in range(copies):
                lines.append(f'Xdriver{i}_{polarity}{k} {out} {src} {power} {polarity}dev w={width:g}')
        lines.append(f'C{out} {out} 0 1f')
        src = out
    return lines


def deck(name, **params):
    body, stop = sag.deck(name, **params)
    body = body.replace('.include "tt/', '.include "sample/')
    tap = 'Cf16 f16 0 21f'
    if body.count(tap) != 1:
        raise ValueError('unexpected clock loading')
    lines = ['.include "sample/hd.spice"', f'Cf16 f16 0 {TAP_FF}f', *driver(), '.save v(ck)']
    for bit in range(3):
        lines += [f'Xcapture{bit} ck q{bit} 0 0 vdd vdd out{bit} dfxtp_1',
                  f'Cout{bit} out{bit} 0 6f', f'.save v(out{bit})']
    return body.replace(tap, '\n'.join(lines)), stop


def measure(t, samples):
    """Check actual SR inputs to the capture bank and every captured output."""
    row = sag.measure(t, samples, True)
    return bank(t, samples, sag.read_times(row['rise_ps'])['f16'])


def bank(t, samples, taps):
    clk = edges(t, samples['ck'], sag.VDD/2)
    ticks = clk['rise_ps']
    if (len(ticks) != len(sag.ROOTS) or min(clk['peak_v']) < .9*sag.VDD or
            max(samples['ck'][0], samples['ck'][-1]) > .1*sag.VDD):
        raise ValueError('invalid capture clock pulse')
    widths = [b-a for a, b in zip(ticks, clk['fall_ps'], strict=True)]
    low = [a-b for a, b in zip(ticks[1:], clk['fall_ps'])]
    gaps = [a-b for a, b in zip(ticks[1:], ticks)]
    delay = [a-b for a, b in zip(ticks, taps, strict=True)]
    if min(delay) <= 0 or max(delay) >= sag.PERIOD:
        raise ValueError('capture clock does not follow the corresponding tap')

    # Sample before the next local clock, including the compressed recovery gap.
    reads = [a+.9*gap for a, gap in zip(ticks, gaps+[sag.PERIOD], strict=True)]
    expected = [(w & 3) + (w >> 2) for w in sag.WORDS]
    actual = [0]*len(ticks)
    outputs, root_misses = {}, []
    setup, hold, slew, cq = [], [], [], []
    settled = list(ticks)
    valid_until = ticks[1:] + [ticks[-1] + sag.PERIOD]
    for bit in range(3):
        data = samples[f'q{bit}']
        pin = f'out{bit}'
        levels = [(w >> bit) & 1 for w in expected]
        slew.extend(check.slews(t, data, sag.VDD))
        for i, (at, read) in enumerate(zip(ticks, reads, strict=True)):
            value, start, stop = band(t, data, at, sag.VDD)
            if value != levels[i]:
                raise ValueError(f'invalid D{bit} at capture {i}')
            setup.append(at-start)
            hold.append(stop-at)
            stored, start, stop = band(t, samples[pin], read, sag.VDD)
            if stored != levels[i]:
                raise ValueError(f'invalid {pin} at read {i}')
            actual[i] |= stored << bit
            settled[i] = max(settled[i], start)
            valid_until[i] = min(valid_until[i], stop)
            # Does the correct local Q also meet the original root-relative guard?
            root_read = sag.ROOTS[i] + 3*sag.PERIOD
            if start > root_read-sag.GUARD or stop < root_read+sag.GUARD:
                root_misses.append([i, pin])
        outputs[pin] = edges(t, samples[pin], sag.VDD/2)
        cq.extend(check.check_changes(pin, outputs[pin], levels, ticks, reads))
    clock_slew = check.slews(t, samples['ck'], sag.VDD)
    slack = dict(setup=min(setup)-BUDGET['setup'], hold=min(hold)-BUDGET['hold'],
                 high=min(widths)-BUDGET['clock_high'], low=min(low)-BUDGET['clock_low'],
                 clock_slew=LIMITS['max_clock_slew_ps']-max(clock_slew),
                 data_slew=LIMITS['max_data_slew_ps']-max(slew),
                 min_slew=min(slew+clock_slew)-LIMITS['min_slew_ps'])
    return dict(captured=actual, missed_at_3t=sorted(root_misses),
                output_edges=outputs, clock_ps=ticks,
                clock_fall_ps=clk['fall_ps'], read_ps=[round(a, 3) for a in reads],
                settle_ps=sag.span([b-a for a, b in zip(ticks, settled)]),
                valid_ps=sag.span([b-a for a, b in zip(settled, valid_until)]),
                latency_ps=sag.span([a-b for a, b in zip(ticks, sag.ROOTS, strict=True)]),
                result_ps=sag.span([a-b for a, b in zip(settled, sag.ROOTS, strict=True)]),
                clock_width_ps=sag.span(widths), low_ps=sag.span(low),
                clock_slew_ps=sag.span(clock_slew), data_slew_ps=sag.span(slew),
                driver_delay_ps=sag.span(delay), clock_to_q_ps=sag.span(cq),
                spacing_ps=sag.span(gaps), available_setup_ps=sag.span(setup),
                available_hold_ps=sag.span(hold),
                slack_ps={key: round(value, 3) for key, value in slack.items()},
                passed=min(slack.values()) >= 0)


def clock_check(rows):
    """Compare high and low margins using the smaller measured slew envelope."""
    if TIGHT['sha256'] != LIMITS['sha256']:
        raise ValueError('Liberty file differs between slew ranges')
    budget = check.budgets(sag.PERIOD, TIGHT)
    ranges = [row['clock_slew_ps'] for row in rows.values()]
    if any(a < TIGHT['min_slew_ps'] or b > TIGHT['max_clock_slew_ps'] for a, b in ranges):
        return None
    return dict(high_ps=round(min(r['clock_width_ps'][0] for r in rows.values()) -
                              budget['clock_high'], 3),
                low_ps=round(min(r['low_ps'][0] for r in rows.values()) -
                             budget['clock_low'], 3))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--quick', action='store_true', help='run the shared sag')
    args = parser.parse_args()
    ports = hd.stage(sag.BUILD/'sample', 'tt')
    if ports['dfxtp_1'] != 'CLK D VGND VNB VPB VPWR Q'.split():
        raise ValueError('unexpected dfxtp_1 pin order')
    rows = {}
    for name, params in trials().items():
        if args.quick and name != 'capture_both':
            continue
        body, stop = deck(name, **params)
        t, samples = sag.simulate(name, body, stop)
        sag.verify_stimulus(t, samples, **params)
        row = rows[name] = measure(t, samples)
        row['step_ps'] = params['step']
        row['deck_sha256'] = sha256(body.encode()).hexdigest()
        print(name, row, flush=True)
    sag.add2.write_json(sag.BUILD / ('capture_quick.json' if args.quick else 'capture.json'),
                        evidence(rows))


def evidence(rows):
    sources = (*sag.add2.DEPENDENCIES, 'area/hd.json', 'reference/hd.py', 'reference/models.sha256',
               'reference/measure.py', 'sync/check.py', 'sync/limits.json',
               'supply/sag.py', 'supply/capture.py', 'supply/clock16.json')
    return dict(ngspice=sag.tool_version(), hd_revision=hd.REV, model_revision=sag.add2.sweep.REV,
                source_sha256={key: hd.digest(sag.SURF/key) for key in sources},
                budget_ps=BUDGET, limits=LIMITS, margin_16ps=clock_check(rows), runs=rows)


if __name__ == '__main__':
    main()
