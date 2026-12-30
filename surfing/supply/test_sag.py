"""Verify deck wiring, receiver failures and the archived supply comparison."""

from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import sag


class Supply(unittest.TestCase):
    def test_split_and_loads(self):
        for name, params in sag.trials():
            body, _ = sag.deck(name, **params)
            lines = body.splitlines()
            self.assertEqual(body.count('Vclk '), 1)
            self.assertFalse(any(line.startswith('Vf') for line in lines))
            self.assertEqual(body.count(' vdd surf_tx'), 4)
            self.assertEqual(body.count(' vdd surf_rx'), 3)
            self.assertEqual(body.count(' timing surf_tap '), 17 if params['extended'] else 11)
            for tap in sag.STROBES:
                self.assertEqual(f'C{tap} {tap} 0 21f' in lines, params['extended'])
            gates = [line.split() for line in lines if ' logic s' in line]
            self.assertEqual(len(gates), 39)
            for i, stage in enumerate(sag.STAGES, 1):
                for out, *_ in stage:
                    gate = next(row for row in gates if row[0] == f'X{out}')
                    self.assertEqual(gate[-5], f'f{i}' if params['assist'] else '0')
                    self.assertEqual(f'Cpad_X{out} f{i} 0 5f' in lines, not params['assist'])

    def test_transistor_cost(self):
        from surfing.area.count import Library
        lib = Library((sag.SURF/path).read_text() for path in sag.add2.DEPENDENCIES
                      if path.endswith('.spice'))
        for extended, count in ((False, 1274), (True, 1334)):
            body, _ = sag.deck('adder', True, extended=extended)
            self.assertEqual(sum(len(lib.expand(line)[1]) for line in body.splitlines()
                                 if line.startswith('X')), count)

    def test_applied_voltage(self):
        t = [0, 900, 950, 1000, 1300, 2000, 2050, 2100, 5000]
        v = {'logic': [1.8, 1.8, 1.71, 1.62, 1.62, 1.62, 1.71, 1.8, 1.8],
             'timing': [1.8]*len(t)}
        sag.verify_stimulus(t, v, 180, 0)
        with self.assertRaisesRegex(ValueError, 'wrong supply'):
            sag.verify_stimulus(t, v, 180, 180)

    def test_lost_and_duplicate_internal_pulses(self):
        times = list(range(5000))
        samples = {node: [sag.VDD]*len(times) for node in ('logic', 'timing')}
        refs = [sag.add2.expected(w, sag.LINKS) for w in sag.WORDS]

        def pulse(pin, start, width):
            values = samples.setdefault(pin, [0.0]*len(times))
            values[start:start+width+1] = [.9] + [1.8]*(width-1) + [.9]

        for root, expected in zip(sag.ROOTS, refs, strict=True):
            pulse('clk', root, sag.PERIOD//2)
            for i, tap in enumerate(sag.TAPS[1:]):
                pulse(tap, root+80+66*i, 160)
            for i, stage in enumerate([[(key,) for key in sag.add2.INPUTS], *sag.STAGES]):
                for key, *_ in stage:
                    pair = sag.add2.rails(key)
                    samples.setdefault(pair[expected[key]], [0.0]*len(times))
                    pulse(pair[1-expected[key]], root+140+66*i, 140)

        sag.pulses(times, samples)
        pulse('cyt', sag.ROOTS[0]+206, 140)
        with self.assertRaisesRegex(ValueError, 'cy: expected 5 pulses, found 6'):
            sag.pulses(times, samples)
        samples['cyt'][:sag.ROOTS[2]] = [0.0]*sag.ROOTS[2]
        with self.assertRaisesRegex(ValueError, 'cy: expected 5 pulses, found 4'):
            sag.pulses(times, samples)

    def test_stored_word_and_deadline(self):
        t = list(range(5000))
        samples, pulses = {}, {}
        for bit in range(3):
            samples[f'q{bit}'] = [0.0]*len(t)
            pulses[f's{bit}'] = [(root+800,) for root in sag.ROOTS]
            for root, value in zip(sag.ROOTS, [0, 6, 1, 2, 3], strict=True):
                at = root + 1000
                samples[f'q{bit}'][at:] = [sag.VDD*((value >> bit) & 1)]*(len(t)-at)
        changes = sag.receiver(t, samples, pulses)
        times = [root+1100 for root in sag.ROOTS]
        self.assertFalse(sag.observation(changes, times)['missed_bits'])
        times[1] -= 100
        self.assertLess(sag.observation(changes, times)['setup_ps'], 0)
        times[1] += 600
        self.assertLess(sag.observation(changes, times)['hold_ps'], 0)
        times[1] += 60
        with self.assertRaisesRegex(ValueError, 'ordered read'):
            sag.observation(changes, times)
        samples['q0'][-1] = 0.0
        with self.assertRaisesRegex(ValueError, 'extra Q change'):
            sag.receiver(t, samples, pulses)


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((HERE / 'results.json').read_text())
        cls.rows = cls.data['runs']

    def test_provenance(self):
        self.assertEqual(self.data['model_revision'], sag.add2.sweep.REV)
        for path in (*sag.add2.DEPENDENCIES, 'supply/sag.py'):
            self.assertEqual(self.data['source_sha256'][path],
                             sha256((sag.SURF/path).read_bytes()).hexdigest(), path)
        self.assertEqual(set(self.rows), set(dict(sag.trials())))
        for name, params in sag.trials():
            body, _ = sag.deck(name, **params)
            row = self.rows[name]
            self.assertEqual(row['deck_sha256'], sha256(body.encode()).hexdigest(), name)
            self.assertEqual(row['step_ps'], params['step'])
            for node in ('logic', 'timing'):
                low = round(sag.VDD - params[node+'_mv']/1000, 3)
                self.assertEqual(row[node+'_v'], [low, sag.VDD])

    def test_replay_crossings(self):
        self.assertEqual(self.data['words'], sag.WORDS)
        self.assertEqual(self.data['root_ps'], sag.ROOTS)
        self.assertEqual(sag.calibration(self.rows), self.data['calibration'])
        for name, params in sag.trials():
            row = self.rows[name]
            self.assertGreaterEqual(row['min_peak_fraction'], .9)
            self.assertLessEqual(row['max_inactive_v'], .3*sag.VDD)
            self.assertGreater(row['min_tx_hold_ps'], 0)
            for pin, edges in row['q_changes'].items():
                bit = int(pin[-1])
                expected = [(word >> bit) & 1 for word in (0, 0, 6, 1, 2, 3)]
                self.assertEqual([i for i, *_ in edges],
                                 [i for i in range(5) if expected[i] != expected[i+1]])
                for i, leave, cross, settle in edges:
                    self.assertLess(sag.ROOTS[i] + row['rise_ps'][f's{bit}'][i], leave)
                    self.assertLess(leave, cross)
                    self.assertLess(cross, settle)
            times = sag.read_times(row['rise_ps'])
            self.assertEqual('f16' in times, params['extended'])
            for key, ticks in times.items():
                self.assertEqual(row['observation'][key], sag.observation(row['q_changes'], ticks))
            if params['extended']:
                stamps = times['f16']
                spacing = sag.span([b-a for a, b in zip(stamps, stamps[1:])])
                self.assertEqual(row['strobe_spacing_ps'], spacing)
            if not name.endswith('_fine'):
                for key, value in sag.shifts(row, self.rows[sag.reference(params)]).items():
                    self.assertEqual(row[key], value, name)

    def test_local_strobe(self):
        for suffix in ('', '_logic', '_timing', '_both'):
            row = self.rows['on_strobe'+suffix]
            self.assertFalse(row['observation']['f16']['missed_bits'])
            self.assertGreater(row['strobe_rise_slew_ps'][0], 20)
        self.assertLess(self.rows['on_strobe_timing']['strobe_spacing_ps'][0], sag.PERIOD)
        self.assertEqual(self.rows['off_strobe_logic']['observation']['f16']['missed_bits'],
                         [[1, 'q1'], [1, 'q2'], [2, 'q0']])
        for key in ('on_both', 'on_strobe_both'):
            self.assertEqual(self.rows[key]['observation']['0']['missed_bits'],
                             [[1, 'q1'], [1, 'q2']])

    def test_refined_timestep(self):
        for name, check in [('on_timing', '0'), ('off_both', 'f10')]:
            coarse, fine = [self.rows[key]['observation'][check] for key in (name, name+'_fine')]
            self.assertEqual(coarse['missed_bits'], fine['missed_bits'])
            self.assertEqual(fine['missed_bits'], [[1, 'q1']])
            self.assertLess(abs(coarse['setup_ps'] - fine['setup_ps']), 1)

    def test_quiet_controls(self):
        on, off = (self.rows[key]['observation'] for key in ('on', 'off'))
        self.assertFalse(on['0']['missed_bits'])
        self.assertEqual(len(off['0']['missed_bits']), 5)
        self.assertFalse(on['100']['missed_bits'] or off['100']['missed_bits'])


if __name__ == '__main__':
    unittest.main()
