"""Evaluate single-input transitions in the pinned SKY130 HD Liberty tables."""

from bisect import bisect_right
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
import re


class OutsideTable(ValueError):
    """A proposed load or slew exceeds the model's characterized range."""


def bracket(axis, query):
    if not axis[0] <= query <= axis[-1]:
        raise OutsideTable(f"{query} outside [{axis[0]}, {axis[-1]}]")
    k = min(bisect_right(axis, query), len(axis) - 1) - 1
    return k, (query - axis[k]) / (axis[k + 1] - axis[k])


@dataclass
class Table:
    slew: list
    load: list
    values: list

    def __call__(self, slew_ps, load_ff):
        i, u = bracket(self.slew, slew_ps)
        j, v = bracket(self.load, load_ff)
        a, b = self.values[i:i + 2]
        return ((1-u) * ((1-v) * a[j] + v * a[j+1])
                + u * ((1-v) * b[j] + v * b[j+1]))


def table(arc, kind):
    # Time and capacitance in the pinned files are in ns and pF respectively.
    _, text = arc.split(f'{kind} ("del_1_7_7") {{')
    rows = [[float(value) * 1000 for value in row.split(",")]
            for row in re.findall('"([^"]+)"', text.split("}", 1)[0])]
    if len(rows) != 9 or any(len(row) != 7 for row in rows):
        raise ValueError(f"unexpected {kind} dimensions")
    return Table(rows[0], rows[1], rows[2:])


def number(text, name, default=None):
    match = re.search(rf"\b{name} : +([.0-9]+);", text)
    if match is None:
        if default is None:
            raise ValueError(f"missing Liberty attribute {name}")
        return default
    return 1000 * float(match[1])


class Library:
    """Use falling and rising input capacitances separately on each net."""

    def __init__(self, path, digest, cells):
        raw = path.read_bytes()
        if sha256(raw).hexdigest() != digest:
            raise ValueError(f"wrong Liberty hash for {path}")
        text = raw.decode()
        template = text.split('lu_table_template ("del_1_7_7") {')[1].split("}")[0]
        if ('variable_1 : "input_net_transition"' not in template
                or 'variable_2 : "total_output_net_capacitance"' not in template):
            raise ValueError("unexpected delay table axes")
        self.cap = {}
        self.limit = {}
        self.arc = {}
        default = number(text, "default_max_transition")
        for cell in cells:
            start = text.index(f'    cell ("sky130_fd_sc_hd__{cell}") {{')
            body = text[start:text.index("\n    }", start)]
            for pin, block in re.findall(r'\n        pin \("(\w+)"\) \{(.*?)\n        }', body, re.S):
                key = f"{cell}.{pin}"
                if 'direction : "input"' in block:
                    self.limit[key] = number(block, "max_transition", default)
                    self.cap[key] = [number(block, edge + "_capacitance") for edge in ("fall", "rise")]
                    continue
                for timing in re.findall(r'\n            timing \(\) \{(.*?)\n            }', block, re.S):
                    source = re.search(r'related_pin : "(\w+)"', timing)[1]
                    key = f"{cell}.{source}"
                    if ("when :" in timing or key in self.arc
                            or 'timing_type : "combinational"' not in timing):
                        raise ValueError(f"unsupported timing arc {key}")
                    inv = 'timing_sense : "negative_unate"' in timing
                    if not inv and 'timing_sense : "positive_unate"' not in timing:
                        raise ValueError(f"non-unate arc {key}")
                    grids = [(table(timing, "cell_" + edge), table(timing, edge + "_transition"))
                             for edge in ("fall", "rise")]
                    self.arc[key] = (inv, grids, number(block, "max_capacitance"),
                                     number(block, "max_transition", default))

    def stage(self, pin, sinks, wire_ff):
        """Return an edge propagator with total pin and wire loading in fF."""
        return self._stage(pin, tuple(sinks), wire_ff)

    @lru_cache(maxsize=8192)
    def _stage(self, pin, sinks, wire_ff):
        inv, grids, limit, transition = self.arc[pin]
        transition = min(transition, *(self.limit[s] for s in sinks))
        loads = [wire_ff + sum(self.cap[s][e] for s in sinks) for e in (0, 1)]
        if max(loads) > limit:
            raise OutsideTable(f"{pin} exceeds {limit} fF")

        def step(edge, slew):
            edge ^= inv
            delay, change = grids[edge]
            out_slew = change(slew, loads[edge])
            if out_slew > transition:
                raise OutsideTable(f"{pin} exceeds {transition} ps")
            return edge, out_slew, delay(slew, loads[edge])

        return step
