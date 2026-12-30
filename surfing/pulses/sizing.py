"""Keep the launch shaper at nominal speed while accelerating later stages."""

from .chain import spine


def tapered(depth, root='clk', prefix='f', loads=None, wire=1, wn=.95, pad=5, drive=2.4,
            short=True):
    """Use 0.8 µm NMOS widths on the first two pairs and wn on the rest."""
    circuit = spine(depth, root, prefix, loads, wire, wn, pad, drive, short)
    launch = {f'X{prefix}neg0', f'X{prefix}clk1', f'X{prefix}neg1', f'X{prefix}clk2'}
    lines = []
    for line in circuit.splitlines():
        if line.split()[0] in launch:
            if not line.endswith(f' vdd inv wn={wn}'):
                raise ValueError(f'unexpected launch inverter: {line}')
            line = line.rsplit('=', 1)[0] + '=0.8'
            launch.remove(line.split()[0])
        lines.append(line)
    if launch:
        raise ValueError(f'missing launch inverters: {sorted(launch)}')
    return '\n'.join(lines)+'\n'
