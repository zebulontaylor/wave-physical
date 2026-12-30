"""Stage one parity network with the same sxor3 pin order for every bench."""

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from surfing.layout.deck import shared
from surfing.tile import run

HERE = Path(__file__).resolve().parent
SURF = HERE.parent
LAYOUTS = {'layout':'parity', 'keeper_layout':'keeper'}


def source(cell):
    if cell in LAYOUTS:
        return shared((SURF/'layout'/f'{LAYOUTS[cell]}.spice').read_text())
    return (HERE/f'{cell}.spice').read_text()


def simulate(dest, corner, files, read):
    """Rebuild the model cards when checking an existing waveform."""
    if read:
        with TemporaryDirectory(dir=dest.parent) as temp:
            run.stage(Path(temp), corner)
            required = {p.name:p.read_text() for p in Path(temp).glob('*.spice')}
        if any((dest/k).read_text() != s for k,s in (required | files).items()):
            raise ValueError(f'stale deck at {dest}')
        log = (dest/'run.log').read_text().lower()
        if 'binary raw file' not in log or any(s in log for s in ('warning','aborted','error')):
            raise ValueError(f'check {dest}/run.log')
    else:
        run.stage(dest, corner)
        for name,text in files.items():
            (dest/name).write_text(text)
        run.simulate(dest)


def stage(dest, corner, cell, body, read=False):
    if cell in LAYOUTS:
        body = body.replace('.xt.pre)', '.xt_pre)').replace('.xf.pre)', '.xf_pre)')
    files = {'parity.spice':source(cell), 'run.sp':body,
             'dual.spice':(SURF / 'cells/dual.spice').read_text()}
    simulate(dest, corner, files, read)
    return dict(cell=cell, cell_sha256=sha256(files['parity.spice'].encode()).hexdigest(),
                deck_sha256=sha256(body.encode()).hexdigest())
