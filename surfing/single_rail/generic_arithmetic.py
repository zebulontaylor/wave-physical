"""Lower unsigned sums of products to SKY130 compressors.

A signed net number denotes a bit and its polarity. For example, -k means
the logical bit is high when wire k is low. This lets most carries drive
the next column directly through inverting cells.
"""

from collections import Counter
from heapq import heapify, heappop, heappush
import json

from . import map as mapper


def _terms(module):
    """Expand each unsigned output into columns of bits and bit products.

    Flatten a nested sum only where the consumer sees the same low bits or
    a bound proves that the intermediate result fits. A truncated carry
    becomes observable if the consuming addition has a wider result.
    """
    inputs = {n for port in module["ports"].values() if port["direction"] == "input"
              for n in port["bits"]}
    by_bit = {}
    for cell in module["cells"].values():
        if cell["type"] == "$scopeinfo":
            continue
        if cell["type"] not in ("$add", "$mul") or any(
                int(cell["parameters"][p], 2) for p in ("A_SIGNED", "B_SIGNED")):
            raise ValueError("compressors require unsigned additions and multiplications")
        for bit in cell["connections"]["Y"]:
            by_bit[bit] = cell

    def expand(bits, precision):
        i = 0
        while i < min(len(bits), precision):
            bit = bits[i]
            if bit == "0":
                i += 1
                continue
            if bit in inputs:
                yield i, (bit,)
                i += 1
                continue
            if bit not in by_bit:
                raise ValueError("expected arithmetic operands or zero padding")
            cell = by_bit[bit]
            pins = cell["connections"]
            y = pins["Y"]
            count = 0
            while i + count < len(bits) and count < len(y) and bits[i + count] == y[count]:
                count += 1
            if not count:
                raise ValueError("cannot expand a high slice of an arithmetic result")
            if cell["type"] == "$mul":
                if any(x != "0" and x not in inputs for x in pins["A"] + pins["B"]):
                    raise ValueError("multipliers require input bits or zero padding")
                terms = [(p + q, (a, b)) for p, a in enumerate(pins["A"]) if a != "0"
                         for q, b in enumerate(pins["B"]) if b != "0"]
            else:
                terms = [term for arg in ("A", "B") for term in expand(pins[arg], precision - i)]
            if i + count < precision and sum(1 << k for k, _ in terms) >= 1 << count:
                raise ValueError("truncated intermediate arithmetic result")
            for k, x in terms:
                yield i + k, x
            i += count

    for name, port in module["ports"].items():
        if port["direction"] == "output":
            width = len(port["bits"])
            columns = [[] for _ in range(width)]
            for k, x in expand(port["bits"], width):
                if k < width:
                    columns[k].append(x)
            yield name, columns


# Relative times rank inputs to compressors. The downstream STA pass
# accounts for actual load, pin arcs and slew before selecting a mapping.
_DELAY = {"and2": 80, "nand2": 52, "nor2": 60, "inv": 40, "xor2": 140,
          "xnor2": 140, "a22oi": 100, "o22ai": 110, "maj3": 160}
_STACKS = ("A1", "A2", "B1", "B2")
_INPUTS = {"inv": ("A",), "maj3": ("A", "B", "C"), "o22ai": _STACKS, "a22oi": _STACKS}


class _Network:
    def __init__(self, module):
        self.ports = {name: port.copy() for name, port in module["ports"].items()}
        self.arrival = {n: 0 for p in self.ports.values() if p["direction"] == "input"
                        for n in p["bits"]}
        self.first = max(self.arrival) + 1
        self.cells = {}

    def gate(self, kind, *sources):
        net = self.first + len(self.cells)
        master = kind + "_1"
        pins = _INPUTS.get(kind, ("A", "B"))
        connections = {p: [abs(n)] for p, n in zip(pins, sources, strict=True)}
        output = mapper.output_pin(master)
        connections[output] = [net]
        name = f"u{net}"
        while name in self.ports:
            name += "_"
        self.cells[name] = dict(
            hide_name=0, type=mapper.PREFIX + master, parameters={}, attributes={},
            port_directions={p: "output" if p == output else "input" for p in connections},
            connections=connections)
        self.arrival[net] = max(self.arrival[abs(n)] for n in sources) + _DELAY[kind]
        return net

    def parity(self, a, b, negative=False):
        kind = "xnor2" if (a < 0) ^ (b < 0) ^ negative else "xor2"
        s = self.gate(kind, a, b)
        return -s if negative else s

    def compress(self, args, *, neg, alternate, last, high):
        """Place the latest input on the second XOR and the direct carry pin."""
        a, b, *third = args
        if third:
            p = self.parity(a, b, neg)
            s = self.parity(p, third[0], neg and not last)
        else:
            s = self.parity(a, b, neg and not last)
        if high:
            return s, None
        if not third:
            if neg:
                c = self.gate("nor2", a, b)
            elif alternate:
                c = -self.gate("nand2", a, b)
            else:
                c = self.gate("and2", a, b)
        elif not alternate:
            c = self.gate("maj3", *args)
        elif neg:
            c = self.gate("o22ai", a, b, p, *third)
        else:
            c = -self.gate("a22oi", a, b, p, *third)
        return s, c

    def reduce(self, columns, variant):
        # When every leaf is a product, alternating AND and NAND is free.
        # Use positive majority carries for addends taken directly from ports.
        alternate = variant == "csa" and all(len(x) == 2 for col in columns for x in col)
        carry, result, steps, leaves = [], [], [], []
        for k, terms in enumerate(columns):
            neg = alternate and k % 2 == 0
            bits, carry = carry, []
            for term in terms:
                if len(term) == 1:
                    n, = term
                else:
                    n = -self.gate("nand2", *term) if neg else self.gate("and2", *term)
                leaves.append([k, n, *term])
                bits.append(n)
            queue = [(self.arrival[abs(n)], n) for n in bits]
            heapify(queue)
            if not queue:
                raise ValueError("empty arithmetic column needs constant logic")
            while len(queue) > 1:
                # A half adder at the start of an even column keeps the last
                # carry input off the two-XOR path through a full adder.
                args = [heappop(queue)[1] for _ in range(2 + len(queue) % 2)]
                s, c = self.compress(args, neg=neg, alternate=alternate, last=not queue,
                                     high=k + 1 == len(columns))
                steps.append([k, s, c, *args])
                heappush(queue, (self.arrival[abs(s)], s))
                if c is not None:
                    carry.append(c)
            n = queue[0][1]
            if n < 0:
                positive = self.gate("inv", n)
                steps.append([k, positive, None, n])
                n = positive
            result.append(n)
        return result, dict(leaves=leaves, steps=steps)

    def module(self):
        names = {name: dict(hide_name=0, bits=p["bits"], attributes={})
                 for name, p in self.ports.items()}
        return dict(ports=self.ports, cells=self.cells, netnames=names, attributes={})


def lower(out, top, *, variant="csa"):
    """Map rtl.json to logic.json and retain the compressor cuts for proof."""
    if variant not in ("csa", "majority"):
        raise ValueError(f"unknown arithmetic lowering {variant}")
    rtl = json.loads((out / "rtl.json").read_text())["modules"][top]
    network = _Network(rtl)
    records = {}
    for name, columns in _terms(rtl):
        bits, records[name] = network.reduce(columns, variant)
        network.ports[name]["bits"] = bits
    (out / "arithmetic.json").write_text(json.dumps(records, indent=2) + "\n")
    (out / "logic.json").write_text(json.dumps({"modules": {top: network.module()}}, indent=2) + "\n")


def _drivers(rtl, module):
    """Validate port order, input identities and the single-driver gate graph."""
    ports = module["ports"]
    if list(ports) != list(rtl["ports"]):
        raise ValueError("arithmetic ports differ")
    available = set()
    for name, expected in rtl["ports"].items():
        port = ports[name]
        bits = port["bits"]
        if (len(bits) != len(expected["bits"]) or port != dict(expected, bits=bits)
                or any(type(n) is not int or n <= 0 for n in bits)
                or module["netnames"][name]["bits"] != bits):
            raise ValueError(f"arithmetic port {name} differs")
        if expected["direction"] == "input":
            if bits != expected["bits"]:
                raise ValueError(f"arithmetic input {name} differs")
            available.update(bits)

    drivers = {}
    for name, cell in module["cells"].items():
        kind = cell["type"].removeprefix(mapper.PREFIX)
        if not kind.endswith("_1") or kind[:-2] not in _DELAY or cell["type"] != mapper.PREFIX + kind:
            raise ValueError(f"unsupported arithmetic gate {name}")
        output = mapper.output_pin(kind)
        pins = {pin: n for pin, (n,) in cell["connections"].items()}
        inputs = _INPUTS.get(kind[:-2], ("A", "B"))
        if pins.keys() != {*inputs, output} or any(type(n) is not int for n in pins.values()):
            raise ValueError(f"invalid arithmetic pins at {name}")
        net = pins[output]
        if net <= 0 or net in available:
            raise ValueError(f"invalid arithmetic driver at {name}")
        if any(n not in available for p, n in pins.items() if p != output):
            raise ValueError(f"undriven or out-of-order input at {name}")
        drivers[net] = dict(type=kind, pins=pins)
        available.add(net)
    return drivers


def _identity(drivers, args, s, carry=None, *, product=False):
    """Check a local sum or product for every valuation of its operand wires."""
    inputs = list(dict.fromkeys(map(abs, args)))
    seen = set(inputs)
    cells = []

    def collect(n):
        if n in seen:
            return
        if n not in drivers:
            raise ValueError(f"arithmetic cut misses input {n}")
        cell = drivers[n]
        for pin, x in cell["pins"].items():
            if pin != mapper.output_pin(cell["type"]):
                collect(x)
        cells.append(cell)
        seen.add(n)

    collect(abs(s))
    if carry is not None:
        collect(abs(carry))
    cut = dict(inputs=inputs, cells=cells, phases=[])
    for word in range(1 << len(inputs)):
        values = mapper.evaluate(cut, word, nets=True)

        def bit(n):
            return values[abs(n)] ^ (n < 0)

        expected = int(all(map(bit, args))) if product else sum(map(bit, args))
        if bit(s) != expected % 2 or (carry is not None and bit(carry) != expected // 2):
            raise ValueError(f"arithmetic identity failed at {s}")


def prove(out, top):
    """Check the weighted arithmetic identity from rtl.json to logic.json.

    Each certificate entry names a local cone in the emitted gates. Its
    truth table proves that replacing the operands with the two outputs
    preserves their value. Only the top column can discard a carry.
    """
    rtl = json.loads((out / "rtl.json").read_text())["modules"][top]
    module = json.loads((out / "logic.json").read_text())["modules"][top]
    records = json.loads((out / "arithmetic.json").read_text())
    drivers = _drivers(rtl, module)
    results = {}
    for name, columns in _terms(rtl):
        record = records[name]
        expected = Counter((k, *term) for k, col in enumerate(columns) for term in col)
        live = Counter()
        for k, n, *term in record["leaves"]:
            key = (k, *term)
            if not expected[key]:
                raise ValueError(f"unexpected term in {name} column {k}")
            expected[key] -= 1
            _identity(drivers, term, n, product=True)
            live[k, n] += 1
        if any(expected.values()):
            raise ValueError(f"missing terms for {name}")
        for k, s, c, *args in record["steps"]:
            if not 1 <= len(args) <= 3 or (c is None and len(args) > 1 and k != len(columns) - 1):
                raise ValueError(f"invalid compressor at {s}")
            for n in args:
                if not live[k, n]:
                    raise ValueError(f"missing operand {n} in {name} column {k}")
                live[k, n] -= 1
            _identity(drivers, args, s, c)
            live[k, s] += 1
            if c is not None:
                live[k + 1, c] += 1
        if live != Counter(enumerate(module["ports"][name]["bits"])):
            raise ValueError(f"arithmetic output bits differ at {name}")
        results[name] = dict(columns=len(columns), terms=len(record["leaves"]),
                             steps=len(record["steps"]))
    return dict(method="weighted bit products and exhaustive compressor identities", outputs=results)
