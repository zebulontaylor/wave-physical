"""Check evaluation paths, generated decks and saved measurements offline."""

from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.cells import characterize as cells
from surfing.fused import aperture, candidate, lut, run, skew


class Fused(unittest.TestCase):
    def test_conduction(self):
        """A partial word cannot complete a path, even through the other rail."""
        lines = (HERE/'parity.spice').read_text().splitlines()
        self.assertIn('.subckt sxor3 at af bt bf ct cf fast yt yf vdd', lines)
        self.assertIn('Xt gt fast yt vdd srail', lines)
        self.assertIn('Xf gf fast yf vdd srail', lines)
        kept = (HERE/'keeper.spice').read_text().splitlines()
        self.assertEqual([p for p in kept if not p.startswith(('*','Xk'))],
                         [p for p in lines if not p.startswith('*')])
        self.assertCountEqual([p for p in kept if p.startswith('Xk')],
                              ['Xkt gt gf vdd pdev w=0.42', 'Xkf gf gt vdd pdev w=0.42'])
        devices = [line.split()[1:4] for line in lines if ' ndev ' in line]
        self.assertEqual(len(devices), 10)
        for bits in product((None, 0, 1), repeat=3):
            high = {p+('t' if v else 'f') for p,v in zip('abc',bits) if v is not None}
            reached = {'0'}
            while True:
                old = reached.copy()
                for d,g,s in devices:
                    if g in high and (d in reached or s in reached):
                        reached.update((d,s))
                if old == reached:
                    break
            target = set() if None in bits else {'gt' if sum(bits)%2 else 'gf'}
            self.assertEqual(reached & {'gt','gf'}, target, bits)

    def test_sequences(self):
        words = run.transitions()
        self.assertCountEqual(zip(words, words[1:]), product(range(8), repeat=2))
        for mode, word in product(('v1', 'fused', 'keeper'), range(8)):
            values = run.expected(word, mode)
            self.assertEqual(values['s'] + 2*values['k'], word.bit_count())

    def test_connected(self):
        self.check_connected('results.json', run.PILOT, ['v1','fused'])
        self.check_connected('reference_tt.json', run.transitions(), ['v1'], ['tt'])
        self.check_connected('pairs.json', run.transitions(), ['keeper'])
        self.check_connected('pairs_extracted.json', run.transitions(), ['keeper'])

    def check_connected(self, filename, words, modes, corners=run.CORNERS):
        result = json.loads((HERE/filename).read_text())
        for path, digest in result['source_sha256'].items():
            self.assertEqual(sha256((run.SURF/path).read_bytes()).hexdigest(), digest, path)
        self.assertEqual(result['resources'], run.resources())
        self.assertEqual(result['words'], words)
        self.assertCountEqual([(r['mode'], r['corner']) for r in result['runs']],
                              product(modes, corners))
        for row in result['runs']:
            self.assertEqual(row['extracted'], filename.endswith('_extracted.json'))
            body, _, period, _ = run.deck(row['mode'], row['corner'], row['wn'], words,
                                          row['step_ps'], row['wire_ff'], row['extracted'])
            self.assertEqual(row['deck_sha256'], sha256(body.encode()).hexdigest())
            self.assertEqual(row['period_ps'], period)
            stages = run.network(row['mode'])
            self.assertEqual(len(row['hop_ps']), len(stages)-1)
            self.assertEqual({p:stage['cell'] for p,stage in row['stages'].items()},
                             {p:op for group in stages for p,op,*_ in group})
            for stage in row['stages'].values():
                self.assertLess(stage['wrong_peak_fraction'], .5)
                self.assertTrue(0 < min(stage['width_ps']) <= max(stage['width_ps'])
                                < stage['recovery_ps'] < period)

    def test_lut(self):
        for corner,c in cells.CORNERS.items():
            result = json.loads((HERE/'keeper'/f'{corner}.json').read_text())
            self.assertEqual(result['circuit'], 'keeper')
            for fanout in (1,2):
                body, *_ = lut.deck(corner, 1+5*fanout, list(lut.stimuli(c)))
                self.assertEqual(sha256(body.encode()).hexdigest(), result['deck_sha256'][str(fanout)])
            for path,digest in result['source_sha256'].items():
                self.assertEqual(sha256((HERE/'keeper'/path).read_bytes()).hexdigest(), digest, path)
            self.assertEqual(result['corner'], corner)
            self.assertCountEqual([(x['fanout'], x['pattern']) for x in result['cells']],
                                  product((1,2), (f'{n:03b}' for n in range(8))))
            for row in result['cells']:
                self.assertNotIn('failures', row)
                self.assertEqual(row['op'], 'sxor3')
                self.assertEqual(row['load_ff'], 1+5*row['fanout'])
                self.assertEqual(row['phase_ps'], [round(p*c.fast/100) for p in cells.PHASE_PCT])
                self.assertEqual(len(row['width_ps']), len(row['phase_ps']))
                self.assertEqual(len(row['delay_ps']), len(row['phase_ps']))
                self.assertLess(row['wrong_peak_fraction'], .5)
                self.assertTrue(0 < min(row['delay_ps']) < row['unassisted_ps'])
                self.assertTrue(0 < row['min_overlap_ps'] <= c.width)
                self.assertTrue(row['width_pass'][2])

    def test_aperture(self):
        for cell in ('parity', 'layout', 'keeper', 'keeper_layout'):
            rows = json.loads((HERE/f'aperture_{cell}.json').read_text())
            shifts = [0] if cell in candidate.LAYOUTS else [0,-25,25]
            self.assertCountEqual([(r['corner'], r['shift_mv']) for r in rows],
                                  product(run.CORNERS, shifts))
            for row in rows:
                self.check_aperture(row, cell)

    def check_aperture(self, row, cell):
        shift = row['shift_mv']
        tests = list(aperture.trials(shift == 0))
        body, *_ = aperture.deck(row['corner'], shift, row['load_ff'], tests)
        if cell in candidate.LAYOUTS:
            body = body.replace('.xt.pre)', '.xt_pre)').replace('.xf.pre)', '.xf_pre)')
        self.assertEqual(row['deck_sha256'], sha256(body.encode()).hexdigest())
        self.assertEqual(row['cell_sha256'], sha256(candidate.source(cell).encode()).hexdigest())
        history = row['history']
        self.assertEqual(history['tested'], 65)
        bad = history['failures']
        self.assertEqual(history['passed'] + len(bad), 65)
        if cell in ('keeper', 'keeper_layout'):
            self.assertEqual(bad, [])
        if cell == 'parity' and row['corner'] == 'tt' and shift == 0:
            self.assertCountEqual([(x['previous'], x['word']) for x in bad],
                                  ((a,b) for a,b in product(range(8),repeat=2) if a^b in (4,5)))
            self.assertEqual((bad[0]['previous'],bad[0]['word']), (7,3))
            self.assertGreater(bad[0]['peak_v'], .9)
        if not shift:
            self.assertEqual(sum(x['tested'] for x in row['noise'].values()), 42)
            self.assertEqual(sum(x['tested'] for x in row['skew'].values()), 96)

    def test_witness(self):
        """Rebuild each test from the saved minimum-overlap pair in the pulse model."""
        for spine, filename in (('.95', 'witness.json'), ('1.15', 'witness115.json')):
            saved = json.loads((HERE/filename).read_text())
            specs = [(s,c) for s in skew.cases(spine) for c in ('keeper', 'keeper_layout')]
            self.assertEqual(len(saved), 24)
            self.assertCountEqual([(s['corner'], s['design'], s['launches'], c) for s,c in specs],
                                  product(run.CORNERS, ('dot4','tile'), (324,10240),
                                          ('keeper','keeper_layout')))
            passed = dict.fromkeys(run.CORNERS, 0)
            for row, (spec, cell) in zip(saved, specs, strict=True):
                self.assertEqual({k:row[k] for k in spec}, spec)
                self.assertEqual(row['cell'], cell)
                corner = spec['corner']
                trials = skew.replay(spec, cell)
                body, *_ = aperture.deck(corner, 0, spec['load_ff'], trials, spec['period_ps'],
                                         465 if corner == 'ss' else None)
                if cell in candidate.LAYOUTS:
                    body = body.replace('.xt.pre)', '.xt_pre)').replace('.xf.pre)', '.xf_pre)')
                self.assertEqual(row['deck_sha256'], sha256(body.encode()).hexdigest())
                self.assertEqual(row['cell_sha256'], sha256(candidate.source(cell).encode()).hexdigest())
                bad = {x['index']:x for x in row['failures']}
                self.assertEqual(len(bad), len(row['failures']))
                self.assertEqual(set(bad), {i for i,e in enumerate(row['events']) if 'delay_ps' not in e})
                for trial, event in zip(trials, row['events'], strict=True):
                    self.assertEqual((event['word'], event['slew_ps']), (trial.word, trial.slew))
                    overlap = min(t+w for t,w in zip(trial.rises,trial.widths))-max(trial.rises)
                    self.assertEqual(event['overlap_ps'], round(overlap,4))
                if cell == 'keeper_layout':
                    i = len(spec['launches_ps']) - 1
                    passed[corner] += i not in bad
                    self.assertIn('delay_ps', row['events'][-1])
                    if (spine, corner, spec['design'], spec['launches']) == ('.95','tt','dot4',324):
                        self.assertEqual((bad[i]['previous'], bad[i]['word']), (7,3))
                        self.assertLess(bad[i]['active_peak_v'], .9)
                        self.assertGreater(row['events'][i]['overlap_ps'], 72)
                    if (spine, corner, spec['design']) == ('1.15','ff','dot4'):
                        self.assertLess(bad[3*(i+1)-1]['active_peak_v'], .9*aperture.CORNERS['ff'].volts)
            self.assertEqual(passed, dict(tt=2,ff=0,ss=0) if spine == '.95' else dict(tt=4,ff=4,ss=0))

    def test_drivers(self):
        """Recreate the five-cell slices from the preceding level of each graph."""
        from surfing.fused import drivers
        saved = json.loads((HERE/'drivers.json').read_text())
        by_id = {(r['spine_um'], r['corner'], r['design'], r['launches']): r for r in saved}
        self.assertEqual(len(saved), 24)
        self.assertEqual(len(by_id), len(saved))
        expected = {'.95':dict(tt=3, ff=1, ss=2), '1.15':dict(tt=3, ff=4, ss=0)}
        for spine in skew.FILES:
            passed = dict.fromkeys(run.CORNERS, 0)
            for spec in skew.cases(spine):
                key = (float(spine), spec['corner'], spec['design'], spec['launches'])
                row = by_id.pop(key)
                self.assertEqual({k:row[k] for k in spec}, spec)
                part = drivers.fixture(spec)
                self.assertEqual(json.loads(json.dumps(part)), row['part'])
                self.assertEqual([n['op'] for n in part['cells']], spec['drivers']+['smaj','sxor3'])
                self.assertEqual([mode['wide'] for mode in row['modes']], [False, True])
                for mode in row['modes']:
                    body, *_ = drivers.deck(spec, part, mode['wide'])
                    self.assertEqual(mode['deck_sha256'], sha256(body.encode()).hexdigest())
                    success = all(e['passed'] for e in mode['measured'])
                    if mode['wide']:
                        self.assertTrue(success)
                    else:
                        passed[spec['corner']] += success
                    for record, measured in zip(part['records'], mode['measured'], strict=True):
                        ones = sum(record['expected'][:3])
                        self.assertEqual(record['expected'][3:], [ones//2, ones%2])
                        events = measured['events']
                        self.assertEqual(len(events), 5)
                        self.assertEqual(measured['passed'], all(e['passed'] for e in events))
                        vdd = aperture.CORNERS[spec['corner']].volts
                        for e in events:
                            if e['passed']:
                                self.assertLess(e['wrong_v'], .5*vdd)
                                self.assertGreaterEqual(e['active_v'], .9*vdd)
                                self.assertGreater(e['width_ps'], 0)
                        if 'overlap_ps' in measured:
                            rise = max(e['rise_ps'] for e in events[:3])
                            fall = min(e['rise_ps']+e['width_ps'] for e in events[:3])
                            self.assertEqual(measured['overlap_ps'], round(fall-rise,3))
            self.assertEqual(passed, expected[spine])
        self.assertFalse(by_id)

    def test_overlap(self):
        rows = json.loads((HERE/'overlap.json').read_text())
        self.assertCountEqual([r['corner'] for r in rows], run.CORNERS)
        for row in rows:
            corner = row['corner']
            tests = skew.overlap_tests(corner)
            body, *_ = aperture.deck(corner, 0, 11, tests)
            self.assertEqual(row['deck_sha256'], sha256(body.encode()).hexdigest())
            self.assertEqual(row['cell_sha256'], sha256(candidate.source('keeper').encode()).hexdigest())
            self.assertEqual(sum(g['tested'] for g in row['cases']), len(tests))
            self.assertCountEqual([g['early'] for g in row['cases']], [0,1,1,2,2])
            for group in row['cases']:
                self.assertEqual(group['tested'], 48 if group['early'] else 192)
                if (corner, group['overlap_ps'], group['early']) == ('ff',48,1):
                    self.assertEqual(group['passed'], 32)
                else:
                    self.assertEqual(group['passed'], group['tested'])
                self.assertEqual(group['passed']<group['tested'], 'first_failure' in group)
                if 'first_failure' in group:
                    first = group['first_failure']
                    self.assertEqual(first['word'], tests[first['index']].word)
                    self.assertIn(first['word'] ^ first['previous'], (4,5))


if __name__ == '__main__':
    unittest.main()
