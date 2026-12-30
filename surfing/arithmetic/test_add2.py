"""Offline checks of the SPICE schedules, receiver tests and archived crossings."""

from array import array
from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import add2


class Adder(unittest.TestCase):
    def test_truth_tables(self):
        self.assertEqual(sorted(add2.WORDS), list(range(16)))
        for links in (0, 7):
            half, full = set(), set()
            for w in add2.WORDS:
                v = add2.expected(w, links)
                half.add((v['a0'], v['b0']))
                full.add((v['a1'], v['b1'], v['cy']))
                self.assertEqual(v['s0'] + 2*v['s1'] + 4*v['s2'], (w & 3) + (w >> 2))
            self.assertEqual((len(half), len(full)), (4, 8))

    def test_root_and_rails(self):
        for a in add2.trials():
            body, _ = add2.deck(**a)
            lines = body.splitlines()
            assisted = a.get('assisted', True)
            taps = [s for s in lines if ' surf_tap ' in s]
            count = 3 + a.get('links', 0) + int(a.get('boundary', False))
            self.assertEqual(len(taps), count if assisted else 0)
            self.assertEqual(body.count('Vclk '), int(assisted))
            self.assertFalse(any(s.startswith('Vf') for s in lines))
            if a.get('boundary'):
                self.assertEqual(body.count(' surf_tx'), 4)
                self.assertEqual(body.count(' surf_rx'), 3)
                self.assertFalse(any(s.startswith(('Va', 'Vb')) for s in lines))

    def test_transistor_counts(self):
        from surfing.area.count import Library
        lib = Library((add2.SURF / key).read_text() for key in add2.DEPENDENCIES
                      if key.endswith('.spice'))
        counts = {'tt_add2': 356, 'tt_links': 1154, 'tt_ports': 1274}
        for a in add2.trials():
            if a['name'] in counts:
                cells = [lib.expand(line) for line in add2.deck(**a)[0].splitlines()
                         if line.startswith('X')]
                self.assertEqual(sum(len(devices) for _, devices in cells), counts[a['name']])

    def test_overlapping_stimulus(self):
        with self.assertRaisesRegex(ValueError, 'overlapping'):
            add2.pwl('clk', [500, 700], 1.8, 180)

    def test_receiver_checks(self):
        # Two launches of 0 + 0 with one pulse per gate and per clock tap.
        args = dict(next(add2.trials()), words=[0, 0])
        stop = add2.deck(**args)[1]
        t = list(range(stop+1))
        v = {key: array('d', [0.] * len(t)) for key in ['clk', 'f0', 'f1', 'f2']}
        for key in add2.expected(0, 0):
            for rail in add2.rails(key):
                v[rail] = array('d', [0.] * len(t))
        schedule = {'clk': (500, 500), 'f0': (570, 200), 'f1': (650, 200), 'f2': (740, 200)}
        for key in add2.INPUTS:
            schedule[key+'f'] = (550, 180)
        for i, gates in enumerate(add2.stages(0)):
            for key, *_ in gates:
                schedule[key+'f'] = (600+80*i, 100)
        for name, (first, width) in schedule.items():
            for start in (first, first+1000):
                v[name][start:start+width+1] = array('d', [.9] + [1.8]*(width-1) + [.9])

        def run():
            return add2.measure(add2.trace(args, t, v), t, v)

        self.assertEqual(run()['output_words'], [0, 0])
        v['s0t'][790] = .6
        with self.assertRaisesRegex(ValueError, 'inactive'):
            run()
        v['s0t'][790] = 1.8
        with self.assertRaisesRegex(ValueError, '3 pulses|found 3'):
            run()
        v['s0t'][790] = 0
        v['s0f'][760:861] = array('d', [1.] * 101)
        with self.assertRaisesRegex(ValueError, 'runt'):
            run()
        v['s0f'][760:861] = array('d', [0.] * 101)
        with self.assertRaisesRegex(ValueError, 'found 1'):
            run()


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((HERE / 'results.json').read_text())
        cls.runs = {row['name']: row for row in cls.data['runs']}

    def test_reproduction(self):
        for key in add2.DEPENDENCIES:
            digest = sha256((add2.SURF / key).read_bytes()).hexdigest()
            self.assertEqual(self.data['source_sha256'][key], digest, key)
        self.assertEqual(self.data['model_revision'], add2.sweep.REV)
        self.assertEqual(len(self.data['runs']), len(self.runs))
        self.assertEqual(set(self.runs), {t['name'] for t in add2.trials()})
        for args in add2.trials():
            deck, _ = add2.deck(**args)
            run = self.runs[args['name']]
            self.assertEqual(run['deck_sha256'], sha256(deck.encode()).hexdigest())
            self.assertEqual(run['period_ps'], args['period'])
            self.assertEqual(run['launches'], len(args.get('words', add2.WORDS)))
            if 'trace_sha256' in run:
                path = HERE / 'traces' / (args['name'] + '.json')
                self.assertEqual(sha256(path.read_bytes()).hexdigest(), run['trace_sha256'])

    def test_all_stage_pulses(self):
        for corner, (vdd, _) in add2.PVT.items():
            for key in ('add2', 'links'):
                name = f'{corner}_{key}'
                data = json.loads((HERE / 'traces' / f'{name}.json').read_text())
                run = self.runs[name]
                self.assertEqual(run['deck_sha256'], data['deck_sha256'])
                self.assertTrue(run['passed'])
                self.assertGreaterEqual(run['min_active_peak_v'], .9*vdd)
                self.assertLessEqual(run['max_inactive_v'], .3*vdd)
                self.assertEqual(data['source']['words'], add2.WORDS)
                self.assertEqual(run['overlap_ps'], add2.overlap(data))
                self.assertEqual(run['overlap_ps'] > 0, key == 'links')
                inputs = [add2.expected(w, data['deck_args'].get('links', 0)) for w in add2.WORDS]
                for node in inputs[0]:
                    pulses = add2.events(data, add2.rails(node))
                    self.assertEqual([k.endswith('t') for _, _, k in pulses], [v[node] for v in inputs])
                for pin in data['pins']['taps'] + ['clk']:
                    self.assertEqual(len(add2.events(data, [pin])), 16)
                self.assertEqual(run['output_words'], [(w & 3) + (w >> 2) for w in add2.WORDS])

    def test_control_pairs(self):
        for tag in add2.PVT:
            delta = add2.LINKS[tag][1]
            for variant in ('add2', 'links'):
                for mode in ('on', 'off'):
                    row = self.runs[f'{tag}_{variant}_{mode}']
                    self.assertEqual(row['output_words'], [4]*4)
                    early, late = row['pair_rise_ps']
                    residual = [round(abs(b-a-row['period_ps']), 4) for a, b in zip(early, late)]
                    self.assertEqual(row['spread_ps'], residual)
                    if mode == 'on':
                        self.assertTrue(row['passed'])
                        self.assertLess(max(residual), 2*delta)
                    else:
                        self.assertFalse(row['passed'])
                        self.assertGreaterEqual(row['window_ps'][0], row['window_ps'][1])
                        self.assertGreater(min(residual), 1.9*delta)

    def test_interval_sweep(self):
        for tag, (_, _, periods) in add2.LINKS.items():
            first, *rest = [self.runs[f'{tag}_rate{p}'] for p in periods]
            self.assertFalse(first['passed'])
            self.assertEqual(first['rise_counts']['clk'], 16)
            if tag == 'ff':
                self.assertEqual(set(first['rise_counts'].values()), {16})
                self.assertEqual(first['output_words'], [(w & 3) + (w >> 2) for w in add2.WORDS])
                self.assertIn('f9: runt at launch 1', first['reason'])
            else:
                self.assertEqual(first['rise_counts']['f0'], 1)
                self.assertLess(first['rise_counts']['s1'], 16)
            for run in rest:
                self.assertTrue(run['passed'])
                self.assertEqual(run['output_words'], [(w & 3) + (w >> 2) for w in add2.WORDS])

    def test_stored_words(self):
        for tag, (vdd, _) in add2.PVT.items():
            name = f'{tag}_ports'
            run = self.runs[name]
            self.assertTrue(run['passed'])
            self.assertGreaterEqual(run['q_min_swing_v'], .9*vdd)
            self.assertEqual((run['q_sample_ps'], run['q_guard_ps']), (2*run['period_ps'], 20))
            data = json.loads((HERE / 'traces' / f'{name}.json').read_text())
            words = add2.vectors(data)['outputs']
            for bit, q in enumerate(data['pins']['q']):
                changes = sorted((t, int(s == 'rise_ps')) for s, times in data['edges'][q].items()
                                 for t in times)
                prev = 0
                for i, (word, output) in enumerate(zip(add2.WORDS, words, strict=True)):
                    value = (((word & 3) + (word >> 2)) >> bit) & 1
                    if prev != value:
                        t, seen = changes.pop(0)
                        self.assertEqual(value, seen)
                        self.assertGreater(t, output['rise_ps'][bit])
                        self.assertLess(t, 500 + (i+2)*run['period_ps'] - 20)
                    prev = value
                self.assertFalse(changes)
