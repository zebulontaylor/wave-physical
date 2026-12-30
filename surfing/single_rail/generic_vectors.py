"""Packed single-rail stimuli and references for a proven combinational mapping.

Bit zero is the first scalar in each design port list. Input sequences depend
only on the width, so competing mappings receive identical launches.
"""

from random import Random

from . import map as mapper


def _draw(width, seed, reserved, patterns=()):
    """Keep distinct words until the available input space is exhausted."""
    limit = 1 << width
    rng = Random(seed)
    chosen = dict.fromkeys(word for word in patterns if word not in reserved)
    count = min(8, limit - len(reserved))
    while len(chosen) < count:
        word = rng.getrandbits(width)
        if word not in reserved:
            chosen[word] = None
    words = list(chosen)
    return (words * 8)[:8]


def word_bursts(width):
    """Generate separate calibration, repair and final qualification streams.

    A one-bit input has only two values. For widths two through four, reserve
    half the input space for the two later bursts and reuse it as needed.
    """
    if type(width) is not int or width < 1:
        raise ValueError("expected a positive input width")
    mask = (1 << width) - 1
    # Each 01 pair contributes one set bit. Keep the high bit on odd widths.
    alternating = ((1 << (width + width % 2)) - 1) // 3
    low = (1 << (width // 2)) - 1
    patterns = [alternating, mask ^ alternating, low, mask ^ low]
    high_bit = 1 << (width - 1)
    directed = [0, mask, mask ^ 1, 1, high_bit, mask ^ high_bit]
    if width < 4:
        training = (patterns * 2)[:8]
    else:
        training = _draw(width, 0x91A7, set(directed), patterns)
    reserved = set(training) if width > 1 else set()
    fresh = _draw(width, 0x3F05, reserved, directed)
    if width >= 5:
        reserved.update(fresh)
    holdout = _draw(width, 0xC284, reserved)
    return dict(training=training, fresh=fresh, holdout=holdout)


def expected(design, words):
    """Evaluate each launch at every relay's D pin with relays treated as wires."""
    limit = 1 << len(design["inputs"])
    bits = []
    for index, word in enumerate(words):
        if type(word) is not int or not 0 <= word < limit:
            raise ValueError(f"input word does not fit at launch {index}")
        bits.append(mapper.evaluate(design, word))
    return bits


def pack(design, relay_bits):
    """Pack final relay values in output port order, independent of cell order."""
    drivers = {cell["pins"]["X"]: cell["name"] for cell in design["cells"]
               if cell["type"] == mapper.RELAY}
    if not design["outputs"] or not set(design["outputs"]) <= drivers.keys():
        raise ValueError("expected a relay driver for each output")
    names = [drivers[net] for net in design["outputs"]]
    return [sum(bits[name] << i for i, name in enumerate(names)) for bits in relay_bits]


def results(design, words):
    """Evaluate and pack the outputs for a stream of input words."""
    return pack(design, expected(design, words))


def bursts(design):
    """Pair each packed input with its result from the proven mapping."""
    return {role: list(zip(words, results(design, words), strict=True))
            for role, words in word_bursts(len(design["inputs"])).items()}


def verify(design, rows):
    """Check an external sequence without changing its order or removing repeats."""
    rows = list(rows)
    if not rows:
        raise ValueError("expected at least one launch")
    outputs = results(design, (word for word, _ in rows))
    for index, ((_, reference), actual) in enumerate(zip(rows, outputs, strict=True)):
        if type(reference) is not int or reference != actual:
            raise ValueError(f"reference mismatch at launch {index}: expected {actual:#x}, got {reference!r}")
    return rows


def load(design, path):
    """Read two unsigned hexadecimal words per line and check both columns."""
    from surfing.compile.emit import vectors

    return verify(design, vectors(path))
