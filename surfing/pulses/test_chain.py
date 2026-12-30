"""Check the pulse generator and archived edge times without ngspice."""

import json
import unittest

import cadence
import fanout
import fused
import keeper
import loading
import measure
import profile_case
import rebuild
import widths
from pulses.chain import spine
from pulses.sizing import tapered


def spread(seq):
    return max(seq)-min(seq)


class CircuitTest(unittest.TestCase):
    def test_local_shaping(self):
        chain = spine(3, prefix='p', root='phi', loads=[1, 4, 7], short=True)
        self.assertIn('Xp0 phi pneg1 p0 vdd surf_tap', chain)
        self.assertIn('Xp1 pclk1 pneg3 p1 vdd surf_tap', chain)
        self.assertIn('Xp2 pclk2 pneg4 p2 vdd surf_tap', chain)
        self.assertIn('Cp0 p0 0 16f', chain)
        self.assertIn('Cp1 p1 0 1f', chain)
        self.assertIn('Cp2 p2 0 1f', chain)
        self.assertTrue(all(line.startswith(('C', 'X')) for line in chain.splitlines()))
        for loads in [[4], [1, 8], [2, -1]]:
            with self.assertRaises(ValueError):
                spine(2, loads=loads)

    def test_mixed_widths(self):
        chain = tapered(8, prefix='p')
        lines = [s for s in chain.splitlines() if s.startswith(('Xpclk', 'Xpneg'))]
        self.assertEqual([s.split()[-1] for s in lines], ['wn=0.8']*4 + ['wn=0.95']*16)
        self.assertEqual(tapered(8, wn=.8), spine(8, short=True))

    def test_crossings(self):
        sample = [0, 1, 1, 0, 0]
        self.assertEqual(measure.events(range(5), sample, 1),
                         [dict(rise_ps=.5, width_ps=2, slew_ps=.6)])
        for bad in [[0, 0, 0], [0, .6, 0], [0, 1, .3], [0, 1, 0, 1, 0]]:
            with self.assertRaises(ValueError):
                measure.events(range(len(bad)), bad, 1, slew=False)
        with self.assertRaises(ValueError):
            measure.events(range(5), [0, 1, .2, 1, 0], 2)

    def test_missing_launch(self):
        case = dict(depth=1, period_ps=10, root_ps=[0])
        with self.assertRaises(ValueError):
            measure.rows(range(10), {'f0': [0]*7+[1, 1, 0]}, case, 'f')


class ArchiveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reports = {key: json.loads((measure.HERE / f'{key}.json').read_text())
                       for key in measure.REPORTS}
        cls.archive = {t: cls.reports[key][t] for key, trials in measure.REPORTS.items()
                       for t in trials}

    def test_inputs_and_one_source(self):
        for key, data in self.reports.items():
            inputs = rebuild.sources(False) if key == 'tracking' else measure.sources(key)
            self.assertEqual(data['source_sha256'], inputs)
            self.assertEqual(data['revision'], measure.sweep.REV)
        for trial in measure.TRIALS:
            self.assertEqual(set(self.archive[trial]), set(measure.PVT))
            for corner, case in self.archive[trial].items():
                with self.subTest(trial=trial, corner=corner):
                    deck, _, fields, overrides = measure.build(corner, trial)
                    self.assertEqual({k: case[k] for k in fields}, fields)
                    controls = [s.split()[0] for s in deck.splitlines() if s.startswith('V')]
                    self.assertEqual(controls, ['Vdd', 'Vclk'] +
                                     (['Vd'] if trial in measure.TRACKING else []))
                    self.assertEqual(len(overrides), 64 if case['shift_mv'] else 0)

    def test_assist_edges(self):
        for trial in measure.TRIALS:
            for corner, case in self.archive[trial].items():
                with self.subTest(trial=trial, corner=corner):
                    period = case['period_ps']
                    sets = ['pulses']
                    if trial == 'short' or trial in measure.SIZING:
                        peaks = case['launch_peak_vdd']
                        self.assertEqual(len(peaks), len(case['root_ps']))
                        if trial == 'faster' and corner in ('tt', 'ff'):
                            self.assertNotIn('leaves', case)
                            self.assertEqual(case['rejected'], 'launch peak below 90% of supply')
                            self.assertLess(max(peaks), .9)
                        else:
                            self.assertGreaterEqual(min(peaks), .9)
                            sets.append('leaves')
                    for key in sets:
                        previous = None
                        for root, wave in zip(case['root_ps'], case[key], strict=True):
                            rises = wave['rise_ps']
                            self.assertEqual(len(rises), case['depth'])
                            last = root
                            for j, (r, w, s) in enumerate(zip(
                                    rises, wave['width_ps'], wave['slew_ps'], strict=True)):
                                self.assertTrue(0 < r-last < period/2)
                                self.assertTrue(0 < s < w < period/2)
                                if previous:
                                    self.assertGreater(r, previous['rise_ps'][j] + previous['width_ps'][j])
                                last = r
                            self.assertGreater(rises[-1]-root, period)
                            previous = wave

    def test_backbone_delay(self):
        for corner in measure.PVT:
            for i in range(4):
                early, nominal, late = [self.archive[t][corner] for t in ('early', 'nominal', 'late')]
                delays = [case['pulses'][i]['rise_ps'][-1] - case['root_ps'][i]
                          for case in (early, nominal, late)]
                self.assertTrue(delays[0] < delays[1] < delays[2])
                self.assertGreater(delays[0], 2*nominal['period_ps'])
                slow, fast = [self.archive[t][corner]['leaves'][i] for t in ('short', 'tapered')]
                self.assertGreater(slow['rise_ps'][-1], fast['rise_ps'][-1])
                self.assertLess(slow['width_ps'][0], slow['width_ps'][1])

    def test_shorter_periods(self):
        for profile in (fused, fanout, keeper):
            with self.subTest(profile=profile.__name__):
                self.check_profile(profile)

    def check_profile(self, profile):
        report = json.loads((measure.HERE / f'{profile.__name__}.json').read_text())
        self.assertEqual(report['source_sha256'], profile.sources())
        self.assertEqual(report['revision'], measure.sweep.REV)
        for corner, period in profile.PERIODS.items():
            case = report['tapered'][corner]
            _, _, _, fields = profile.build(corner)
            self.assertEqual({k: case[k] for k in fields}, fields)
            self.assertGreaterEqual(min(case['launch_peak_vdd']), .9)
            for root, row, leaf in zip(case['root_ps'], case['pulses'], case['leaves'], strict=True):
                self.assertGreater(leaf['rise_ps'][-1] - root, period)
                self.assertEqual(len(leaf['rise_ps']), profile.DEPTH)
                for tap, rise, width, slew in zip(row['rise_ps'], leaf['rise_ps'],
                                                    leaf['width_ps'], leaf['slew_ps'], strict=True):
                    self.assertTrue(0 < rise-tap < period/2)
                    self.assertTrue(0 < slew < width < period/2)

    def check_data(self, archive, lighter):
        for corner in measure.PVT:
            spread_by_trial = {}
            for trial in ('assisted', 'control'):
                case = archive[trial][corner]
                if lighter:
                    _, _, _, fields = loading.build(corner, trial)
                    self.assertEqual({k: case[k] for k in fields}, fields)
                if 'rejected' in case:
                    self.assertEqual((corner, trial), ('ss', 'control'))
                    self.assertNotIn('data', case)
                    diag = case['rail_diagnostics']
                    self.assertEqual(len(diag), measure.RELAYS+1)
                    if not lighter:
                        self.assertTrue(all(min(row[p]['peak_vdd']) >= .9
                                            for row in diag[:3] for p in 'tb'))
                        self.assertLess(diag[3]['t']['peak_vdd'][0], .9)
                        self.assertEqual(len(diag[8]['t']['rise_ps']), 3)
                        self.assertEqual(len(diag[9]['t']['rise_ps']), 2)
                        self.assertLess(max(diag[-1][p]['max_vdd'] for p in 'tb'), .5)
                    continue
                period = case['period_ps']
                data = case['data']
                self.assertEqual(data['bits'], measure.BITS)
                self.assertEqual(len(data['rise_ps']), measure.RELAYS+1)
                previous = case['root_ps']
                for j, (r, w, x) in enumerate(zip(data['rise_ps'], data['width_ps'],
                                                  data['phase_ps'], strict=True)):
                    self.assertEqual(len(r), len(measure.BITS))
                    self.assertTrue(all(0 < t-p < period/2 for p, t in zip(previous, r, strict=True)))
                    self.assertTrue(all(0 < width < period for width in w))
                    self.assertTrue(all(t+width < n for t, width, n in zip(r, w, r[1:])))
                    self.assertEqual(x, [round(t-row['rise_ps'][j+1], 3)
                                         for t, row in zip(r, case['pulses'], strict=True)])
                    previous = r
                self.assertTrue(all(t-p > period
                                    for t, p in zip(previous, data['rise_ps'][0], strict=True)))
                spread_by_trial[trial] = spread(data['phase_ps'][-1])
            assisted = archive['assisted'][corner]['data']['phase_ps']
            if corner == 'ss' and not lighter:
                self.assertGreater(spread(assisted[-1]), spread(assisted[0]))
                self.assertLess(spread(assisted[-1][2:]), spread(assisted[0][2:]))
            else:
                self.assertLess(spread(assisted[-1]), spread(assisted[0]))
            if 'control' in spread_by_trial:
                self.assertLess(spread_by_trial['assisted'], spread_by_trial['control'])

    def test_data_history(self):
        self.assertIn('rejected', self.archive['control']['ss'])
        self.check_data(self.archive, lighter=False)

    def test_data_load(self):
        report = json.loads((measure.HERE / 'loading.json').read_text())
        self.assertEqual(report['source_sha256'], rebuild.sources(True))
        self.assertEqual(report['revision'], measure.sweep.REV)
        self.assertIn('data', report['control']['ss'])
        self.check_data(report, lighter=True)

    def test_inverter_widths(self):
        report = json.loads((measure.HERE/'widths.json').read_text())
        self.assertEqual(report['source_sha256'], widths.sources())
        self.assertEqual(report['revision'], measure.sweep.REV)
        for network in widths.NETWORKS:
            for width in widths.WIDTHS:
                for corner in measure.PVT:
                    case = report[network][width][corner]
                    _, _, _, fields = widths.build(network, width, corner)
                    self.assertEqual({k: case[k] for k in fields}, fields)
                    self.assertGreaterEqual(min(case['launch_peak_vdd']), .9)
                    for root, wave in zip(case['root_ps'], case['leaves'], strict=True):
                        self.assertEqual(len(wave['rise_ps']), case['depth'])
                        self.assertGreater(wave['rise_ps'][-1]-root, case['period_ps'])
                        self.assertTrue(all(0 < s < w < case['period_ps']/2
                                            for s, w in zip(wave['slew_ps'], wave['width_ps'],
                                                            strict=True)))

    def test_tighter_spacing(self):
        report = json.loads((measure.HERE/'cadence.json').read_text())
        self.assertEqual(report['source_sha256'], cadence.sources())
        self.assertEqual(report['revision'], measure.sweep.REV)
        for corner, period in cadence.PERIODS.items():
            case = report['fanout'][cadence.WIDTH][corner]
            _, _, _, fields = cadence.build(corner)
            self.assertEqual({k: case[k] for k in fields}, fields)
            self.assertGreaterEqual(min(case['launch_peak_vdd']), .9)
            for i, row in enumerate(case['leaves']):
                self.assertEqual(len(row['rise_ps']), fanout.DEPTH)
                self.assertGreater(row['rise_ps'][-1] - case['root_ps'][i], period)
                if i:
                    prev = case['leaves'][i-1]
                    for r, w, n in zip(prev['rise_ps'], prev['width_ps'], row['rise_ps'], strict=True):
                        self.assertLess(r+w, n)

    def test_individual_profiles(self):
        trials = [('ss', 2450, '1.15'), ('ff', 550, '1.25'), ('ff', 550, '1.35'),
                  ('tt', 800, '1.35'), ('ss', 2450, '1.35')]
        for corner, period, width in trials:
            with self.subTest(corner=corner, period=period, width=width):
                name, deck, _, setup = profile_case.build('fanout', corner, period, width)
                report = json.loads((measure.HERE/f'{name}.json').read_text())
                self.assertEqual(report['source_sha256'], profile_case.sources())
                self.assertEqual(report['revision'], measure.sweep.REV)
                case = report['fanout'][width][corner]
                self.assertEqual({k: case[k] for k in setup}, setup)
                self.assertEqual(deck.count(' vdd inv wn=0.8\n'), 4)
                self.assertEqual(deck.count(f' vdd inv wn={width}\n'), 2*fanout.DEPTH)
                self.assertGreaterEqual(min(case['launch_peak_vdd']), .9)
                for root, leaf in zip(case['root_ps'], case['leaves'], strict=True):
                    r = leaf['rise_ps']
                    self.assertEqual(len(r), fanout.DEPTH)
                    self.assertTrue(all(0 < b-a < period/2 for a, b in zip([root]+r, r)))
                    self.assertGreater(r[-1] - root, period)
                    self.assertTrue(all(0 < s < w < period/2 for s, w in zip(
                        leaf['slew_ps'], leaf['width_ps'], strict=True)))


if __name__ == '__main__':
    unittest.main()
