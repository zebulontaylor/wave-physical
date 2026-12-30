"""Generate a traveling edge and locally shaped assist pulses."""


def spine(depth, root='clk', prefix='f', loads=None, wire=1, wn=.8, pad=5, drive=2.4,
          short=False):
    """Return a deck fragment driving prefix0 through prefix(depth-1).

    Supply loads as the dual-rail gate count on each output. The default
    expects 20 fF on each tap. The inverter pair and shaper each include
    wire fF on their outputs. Set short to narrow the first pulse.
    """
    loads = [4]*depth if loads is None else loads
    if depth < 1 or len(loads) != depth or not all(0 <= n <= 7 for n in loads):
        raise ValueError('need one load count between 0 and 7 per tap')
    lines = []
    a = [root] + [f'{prefix}clk{j}' for j in range(1, depth + 3)]
    b = [f'{prefix}neg{j}' for j in range(depth + 2)]
    for j, neg in enumerate(b):
        lines.extend([f'X{neg} {a[j]} {neg} vdd inv wn={wn}',
                      f'X{a[j+1]} {neg} {a[j+1]} vdd inv wn={wn}',
                      f'C{neg} {neg} 0 {wire}f',
                      f'C{a[j+1]} {a[j+1]} 0 {wire}f'])
    for j, count in enumerate(loads):
        p = f'{prefix}{j}'
        stop = j+1 if j == 0 and short else j+2
        gain = max(1, count/4)
        lines.append(f'X{p} {a[j]} {b[stop]} {p} vdd surf_tap wn={drive*gain}')
        lines.append(f'C{p} {p} 0 {wire + pad * max(0,4-count)}f')
    # The unused shaper inputs at either end have gate load too.
    for j, node in enumerate([b[0], b[2 if short else 1], a[depth], a[depth+1]]):
        lines.append(f'X{prefix}end{j} {node} {prefix}unused{j} vdd inv wn=.7')
    return '\n'.join(lines) + '\n'
