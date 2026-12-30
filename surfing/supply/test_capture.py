"""Exercise the loaded strobe and HD capture checks without ngspice."""

from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import capture
from capture import sag


def fixture(width=220):
    t = list(range(5000))
    samples = {pin: [0.0]*len(t) for pin in ('ck', 'q0', 'q1', 'q2', 'out0', 'out1', 'out2')}

    def transition(pin, stamp, duration, value):
        y = samples[pin]
        a, b = stamp-duration//2, stamp+duration//2
        start, end = y[a-1], value*sag.VDD
        for i in range(a, b):
            y[i] = start + (end-start)*(i-a)/duration
        y[b:] = [end]*(len(t)-b)

    taps = [root+1160 for root in sag.ROOTS]
    for root, word in zip(sag.ROOTS, (0, 6, 1, 2, 3), strict=True):
        transition('ck', root+1250, 26, 1)
        transition('ck', root+1250+width, 26, 0)
        for bit in range(3):
            level = (word >> bit) & 1
            transition(f'q{bit}', root+930, 60, level)
            transition(f'out{bit}', root+1390, 60, level)
    return t, samples, taps


class Bank(unittest.TestCase):
    def test_clock_limits(self):
        self.assertTrue(capture.bank(*fixture())['passed'])
        for width, failed in ((180, 'high'), (330, 'low')):
            row = capture.bank(*fixture(width))
            self.assertEqual(row['captured'], [0, 6, 1, 2, 3])
            self.assertFalse(row['passed'])
            self.assertLess(row['slack_ps'][failed], 0)

    def test_wrong_q(self):
        t, samples, taps = fixture()
        samples['out1'] = [0.0]*len(t)
        with self.assertRaisesRegex(ValueError, 'invalid out1'):
            capture.bank(t, samples, taps)

    def test_slew_envelope(self):
        rows = {'a': capture.bank(*fixture()), 'b': capture.bank(*fixture())}
        self.assertIsNotNone(capture.clock_check(rows))
        rows['b']['clock_slew_ps'] = [13, 17]
        self.assertIsNone(capture.clock_check(rows))

    def test_bank_load(self):
        cell = json.loads((sag.SURF/'area/hd.json').read_text())['cells']['dfxtp_1']
        devices = cell['n']['fingers'] + cell['p']['fingers']
        body, _ = capture.deck('capture', **capture.trials()['capture'])
        self.assertEqual(3*devices + body.count('Xdriver'), 78)
        self.assertNotIn('Vck ', body)
        for i in range(3):
            self.assertIn(f'Xcapture{i} ck q{i} 0 0 vdd vdd out{i} dfxtp_1', body)
            self.assertIn(f'Cout{i} out{i} 0 6f', body)

    def test_archive(self):
        data = json.loads((HERE/'capture.json').read_text())
        self.assertEqual(data['hd_revision'], capture.hd.REV)
        self.assertEqual(data['limits'], capture.LIMITS)
        self.assertEqual(data['budget_ps'], capture.BUDGET)
        for path, digest in data['source_sha256'].items():
            self.assertEqual(digest, capture.hd.digest(sag.SURF/path), path)
        self.assertEqual(set(data['runs']), set(capture.trials()))
        self.assertEqual(data['margin_16ps'], capture.clock_check(data['runs']))
        for name, params in capture.trials().items():
            body, _ = capture.deck(name, **params)
            self.assertEqual(body.count(' dfxtp_1'), 3)
            self.assertEqual(body.count('Vclk '), 1)
            row = data['runs'][name]
            self.assertEqual(sha256(body.encode()).hexdigest(), row['deck_sha256'])
            self.assertEqual(row['captured'], [0, 6, 1, 2, 3])
            self.assertEqual(row['step_ps'], params['step'])
            misses = [[1, 'out1'], [1, 'out2']] if params['timing_mv'] else []
            self.assertEqual(row['missed_at_3t'], misses, name)
            self.assertGreater(row['valid_ps'][0], 0)
            self.assertTrue(row['passed'], name)
            self.assertEqual(row['passed'], min(row['slack_ps'].values()) >= 0)
            for check, values, budget in [('high', 'clock_width_ps', 'clock_high'),
                                          ('low', 'low_ps', 'clock_low'),
                                          ('setup', 'available_setup_ps', 'setup'),
                                          ('hold', 'available_hold_ps', 'hold')]:
                self.assertAlmostEqual(row['slack_ps'][check],
                                       row[values][0] - capture.BUDGET[budget], places=3)
            ticks = row['clock_ps']
            falls = row['clock_fall_ps']
            self.assertEqual(row['clock_width_ps'], sag.span([a-b for a, b in zip(falls, ticks)]))
            self.assertEqual(row['low_ps'], sag.span([a-b for a, b in zip(ticks[1:], falls)]))
            for bit in range(3):
                pin = f'out{bit}'
                levels = [(v >> bit) & 1 for v in row['captured']]
                capture.check.check_changes(pin, row['output_edges'][pin], levels,
                                            ticks, row['read_ps'])


if __name__ == '__main__':
    unittest.main()
