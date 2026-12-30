"""Exercise the monitor readout and independent aperture checks."""

import csv
import itertools
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import monitor


class MonitorTests(unittest.TestCase):
    def test_matched_liberty_points(self):
        with (monitor.HERE / 'results.csv').open() as stream:
            grid = {(r['process'], int(r['temp_c']), int(r['mv'])): r for r in csv.DictReader(stream)}
        self.assertEqual(set(grid), set(monitor.GRID))
        self.assertEqual({r['decision'] for r in grid.values()}, {'request'})
        self.assertEqual({key for key, r in grid.items() if float(r['d_guard_ps']) < 0},
                         {('tt', 25, 1400), ('ss', -40, 1440)})
        base = monitor.HERE.parent
        libs = json.loads((base / 'lib/manifest.json').read_text())['corners']
        taps = json.loads((base / 'taps/results.json').read_text())['corners']
        mismatch = set()
        for name, point in libs.items():
            if not point['in_range']:
                continue
            key = (point['process'], point['temperature_c'], round(1000*point['voltage_v']))
            if name == 'ff_n40C_1v76':
                self.assertEqual(taps[name]['decision'], 'unresolved')
            elif int(grid[key]['clk_code']) != taps[name]['clk_code']:
                mismatch.add(name)
        self.assertEqual(mismatch, {'tt_025C_1v80', 'tt_100C_1v80', 'ff_100C_1v65',
                                    'ff_n40C_1v65', 'ss_n40C_1v44', 'ss_100C_1v40'})

    def test_decision(self):
        valid = {('11', '00'): 1, ('01', '10'): 2, ('00', '11'): 3}
        for rise, fall in itertools.product(('00', '01', '10', '11'), repeat=2):
            with self.subTest(rise=rise, fall=fall):
                code, decision = monitor.decision(rise, fall, '11', '00')
                self.assertEqual(code, valid.get((rise, fall), 0))
                self.assertEqual(decision == 'request', bool(code))
        self.assertEqual(monitor.decision('11', '00', '01', '00'), (0, 'unsettled'))
        self.assertEqual(monitor.decision('01', '10', '11', '01'), (0, 'unsettled'))
        self.assertEqual(monitor.decision('01', '1X', '11', '00'), (0, 'unknown'))
        self.assertEqual(monitor.decision('10', '01', '11', '00'), (0, 'order'))

    def test_rails(self):
        for levels, expected in [([0, .1], '0'), ([.9, 1], '1'), ([0, 1], 'X'), ([.5, .6], 'X')]:
            self.assertEqual(monitor.read_bit([1, 3], levels, 2, 1.), expected)
        with self.assertRaises(ValueError):
            monitor.read_bit([1, 3], [.9, 1], 4, 1.)

    def test_later_capture_changes_do_not_change_first_or_fifth(self):
        events = {}
        for name, k in [('near_rise', 1), ('near_fall', 1), ('far_rise', 2), ('far_fall', 3)]:
            old, new = '01' if name.endswith('rise') else '10'
            offset = (k-1) * 10000
            events[name] = dict(k=k, reads=old*(k-1)+new*(7-k), prev_ps=offset,
                                next_ps=offset+10000, start_ps=offset+40,
                                delay_ps=offset+90, end_ps=offset+140,
                                q_ps=offset+10300, q_ready_ps=offset+10400, read_ps=offset+19800)
        monitor.validate(events)
        row = monitor.summarize(events)
        self.assertEqual((row['clk_code'], row['decision']), (2, 'request'))
        # 40 ps after the second edge, less 2 × 15 ps and 20 ps.
        self.assertEqual((row['d_guard_ps'], row['limiting']), (-10, 'far_fall_old'))
        events['far_fall']['reads'] = '100000'
        with self.assertRaises(ValueError):
            monitor.validate(events)

    def test_new_value_guard(self):
        event = dict(start_ps=9930, end_ps=9980, prev_ps=0, next_ps=10000,
                     k=1, delay_ps=9950, reads='111111')
        events = {tap + '_' + edge: event | dict(reads=('1' if edge == 'rise' else '0') * 6)
                  for tap in ('near', 'far') for edge in ('rise', 'fall')}
        self.assertEqual(monitor.summarize(events)['d_guard_ps'], -15)


if __name__ == '__main__':
    unittest.main()
