"""Pack trusted input/answer pairs for the fixed and calibrated gate benches."""

from hashlib import sha256
from pathlib import Path
import re
import sys

WORDS = 10_000
FILE = "vectors.hex"
EDA = str(Path(__file__).resolve().parents[3] / "wave-eda")


def widths(spec):
    totals = []
    seen = {"clk"}
    for bank in ("launch", "capture"):
        total = 0
        for name, width in spec[bank]:
            if (not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) or name in seen
                    or type(width) is not int or width < 1):
                raise ValueError(f"invalid or repeated {bank} port {name!r}")
            seen.add(name)
            total += width
        if not 1 <= total <= 64:
            raise ValueError(f"expected 1 to 64 {bank} bits, got {total}")
        totals.append(total)
    return tuple(totals)


def _inputs(manifest, vectors):
    """Read frontend port order and a width declaration followed by hex pairs."""
    if EDA not in sys.path:
        sys.path.insert(0, EDA)
    from frontend import check_wave

    design = check_wave.read_manifest(manifest)
    if not design["top"].endswith("_wave") or design["clock"] != "clk":
        raise ValueError("expected a matching _wave top with clock clk")
    raw = vectors.read_bytes()
    lines = raw.decode("ascii").splitlines()
    if len(lines) != WORDS + 2:
        raise ValueError(f"expected two port headers and {WORDS} input/answer pairs")
    spec = dict(manifest_sha256=sha256(manifest.read_bytes()).hexdigest(),
                vectors_sha256=sha256(raw).hexdigest())
    for bank, line in zip(("launch", "capture"), lines):
        tokens = line.split()
        ports = [token.partition(":") for token in tokens[1:]]
        if (tokens[:1] != [bank] or [p for p, _, _ in ports] != design[bank]
                or any(not re.fullmatch(r"[1-9][0-9]?", width) for _, _, width in ports)):
            raise ValueError(f"expected {bank} name:width pairs in manifest order")
        spec[bank] = [[name, int(width)] for name, _, width in ports]
    n, m = widths(spec)
    words, answers = [], {}
    distinct = set()
    for i, line in enumerate(lines[2:]):
        pair = line.split()
        if len(pair) != 2 or not all(re.fullmatch("[0-9A-Fa-f]{1,16}", t) for t in pair):
            raise ValueError(f"launch {i}: expected two unsigned hex words")
        data, answer = (int(t, 16) for t in pair)
        if data >= 1 << n or answer >= 1 << m:
            raise ValueError(f"launch {i}: input or answer exceeds declared width")
        if answers.setdefault(data, answer) != answer:
            raise ValueError(f"launch {i}: conflicting answers for input {data:x}")
        if i < WORDS - 1:
            distinct.add(answer)
        words.append(f"{(answer << n) | data:0{(m+n+3)//4}x}\n")
    # The bench compares indices i-1 and i-2 on edges 2 through Words-1.
    if len(distinct) == 1:
        raise ValueError("answers do not distinguish one-cycle and two-cycle capture")
    return design, spec, "".join(words).encode("ascii")


def read(top, manifest, vectors):
    design, spec, packed = _inputs(manifest, vectors)
    if design["top"] != top:
        raise ValueError(f"expected frontend manifest for routed top {top}")
    return spec, packed


def validate_inputs(sources, manifest, vectors, *, merge=False):
    """Check RTL, packing and test vectors before routing a custom design."""
    design, spec, _ = _inputs(manifest, vectors)
    from frontend import check_wave

    module = check_wave.elaborate(design["top"], sources, merge=merge)
    ports = module["ports"]
    if set(ports) != {"clk", *design["launch"], *design["capture"]}:
        raise ValueError("RTL ports differ from the frontend manifest")
    for name, width in spec["launch"] + spec["capture"]:
        port = ports[name]
        if len(port["bits"]) != width or port.get("upto") or port.get("offset"):
            raise ValueError(f"expected a {width}-bit port {name} with bit 0 least significant")
    return spec, check_wave.check(module, design)


def check_ports(top, spec, netlist):
    """Match OpenROAD's scalar and descending, zero-based bus declarations."""
    widths(spec)
    expected = {"clk": ("input", 1)}
    for bank, direction in (("launch", "input"), ("capture", "output")):
        for name, width in spec[bank]:
            expected[name] = (direction, width)
    module = re.match(r"\s*module\s+(\w+)\s*\(([^;]*)\);", netlist)
    if not module or module[1] != top or not top.endswith("_wave"):
        raise ValueError(f"expected routed module {top} ending in _wave")
    ports = [name.strip() for name in module[2].split(",")]
    if sorted(ports) != sorted(expected):
        raise ValueError(f"{top}: routed ports differ from the manifest")
    for name, (direction, width) in expected.items():
        bus = "" if width == 1 else rf"\[{width-1}:0\]\s+"
        if not re.search(rf"^\s*{direction}\s+{bus}{name}\s*;", netlist, re.M):
            raise ValueError(f"{top}: expected {width}-bit {direction} {name}")


def bits(ports):
    return [name if width == 1 else f"{name}[{i}]" for name, width in ports for i in range(width)]


def bench(name, spec):
    """Only validated identifiers and integer offsets enter the generated HDL."""
    n, m = widths(spec)
    ports = []
    for bank, bus in (("launch", "data"), ("capture", "result")):
        offset = 0
        for port, width in spec[bank]:
            ports.append(f".{port}({bus}[{offset} +: {width}])")
            offset += width
    stimulus = f'''$readmemh("../gate/{name}/{FILE}", vectors);
        for (int i = 0; i < Words; i++) begin
            if ($isunknown(vectors[i])) $fatal(1, "Missing vector %0d", i);
            {{answers[i], stream[i]}} = vectors[i];
        end'''
    return dict(INPUT_BITS=n, OUTPUT_BITS=m, PORTS=", ".join(ports), SEED="", FUNCTIONS="",
                STATE="logic [N+M-1:0] vectors [0:Words-1];", STIMULUS=stimulus)


def saved(folder, info):
    """Read exactly the {answer, input} words consumed by $readmemh."""
    for key in ("manifest_sha256", "vectors_sha256"):
        if not re.fullmatch("[0-9a-f]{64}", info["custom"].get(key, "")):
            raise ValueError(f"invalid custom {key}")
    raw = (folder / FILE).read_bytes()
    if sha256(raw).hexdigest() != info["sha256"][FILE]:
        raise ValueError(f"{FILE} differs from the gate export")
    n, m = widths(info["custom"])
    digits = (n + m + 3) // 4
    if len(raw) != WORDS * (digits + 1) or not re.fullmatch(rb"(?:[0-9a-f]{%d}\n)+" % digits, raw):
        raise ValueError(f"invalid {FILE} encoding or length")
    packed = [int(word, 16) for word in raw.splitlines()]
    if max(packed) >= 1 << (n + m):
        raise ValueError(f"nonzero padding in {FILE}")
    return [(word & ((1 << n) - 1), word >> n) for word in packed]
