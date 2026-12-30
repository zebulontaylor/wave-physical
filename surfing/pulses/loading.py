"""Change only the rail loads of the connected six-word experiments."""

from hashlib import sha256

import measure


def build(corner, trial):
    deck, nodes, case, _ = measure.build(corner, trial)
    name = f'{corner}_{trial}_light'
    lines = deck.splitlines()
    lines[lines.index('.option scale=1u')] += ' klu'
    start = lines.index('.include "../models/lod.spice"')
    end = lines.index('.include "../../../surfing/and.spice"')
    lines[start:end+1] = [f'.include "{corner}/models.spice"', f'.include "{corner}/and.spice"']
    # Reduce both rails by 2 fF at each buffer, including the terminal load.
    changed = 0
    for i, line in enumerate(lines):
        if line.startswith(('Ct', 'Cb')) and not line.startswith(('Ct0 ', 'Cb0 ')):
            cap = int(line.split()[-1][:-1])
            if cap not in (7, 12):
                raise ValueError(line)
            lines[i] = line.rsplit(' ', 1)[0] + f' {cap-2}f'
            changed += 1
    if changed != 2*measure.RELAYS:
        raise ValueError('data rail count')
    deck = ('\n'.join(lines)+'\n').replace(f'{corner}_{trial}', name)
    case['deck_sha256'] = sha256(deck.encode()).hexdigest()
    return name, deck, nodes, case


def sources():
    files = ('tile/shared.py', 'pulses/loading.py', 'pulses/variants.py')
    return measure.sources('tracking') | {f: sha256((measure.SURF/f).read_bytes()).hexdigest()
                                         for f in files}
