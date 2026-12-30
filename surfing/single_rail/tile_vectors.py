"""Directed 2×2 bursts with the row and column packing of tiledcompact_wave."""

# Each tuple gives row 0, row 1, column 0 and column 1. The first row
# and column reproduce the corresponding single-dot input stream.
BURSTS = {
    "training": (
        (0xeb54, 0x0d74, 0xfd8b, 0x53e7),
        (0xf8eb, 0x5cca, 0x74ff, 0xdfdb),
        (0x5cca, 0xf8eb, 0xdfdb, 0x74ff),
        (0x8bd5, 0xa4a5, 0x62c4, 0x03e6),
        (0xc87d, 0x5ccf, 0xfcfa, 0x1bfd),
        (0x5ccf, 0xc87d, 0x1bfd, 0xfcfa),
        (0x0d74, 0xeb54, 0x53e7, 0xfd8b),
        (0xa4a5, 0x8bd5, 0x03e6, 0x62c4),
    ),
    "fresh": (
        (0x97e2, 0x0040, 0x6ba0, 0xc30c),
        (0xdede, 0xede8, 0x65fc, 0x9ee1),
        (0xede8, 0xdede, 0x9ee1, 0x65fc),
        (0xeb6c, 0x36d5, 0xb96a, 0x6dd6),
        (0x0040, 0xe06a, 0xc30c, 0xcda3),
        (0xeffd, 0x8eda, 0xcffe, 0xd7de),
        (0xf9a3, 0xf26f, 0xdb7e, 0x2c90),
        (0xcec1, 0x97e2, 0xafee, 0x6ba0),
        (0x8eda, 0xcec1, 0xd7de, 0xafee),
        (0x36d5, 0xeb6c, 0x6dd6, 0xb96a),
        (0xe06a, 0xf9a3, 0xcda3, 0xdb7e),
        (0xf26f, 0xeffd, 0x2c90, 0xcffe),
    ),
    "challenge": (
        (0x0000, 0x0000, 0x0000, 0x0000),
        (0xffff, 0xffff, 0xffff, 0xffff),
        (0xe8f3, 0x0000, 0x0c09, 0xffff),
        (0x99ff, 0xff00, 0xb7ce, 0x00ff),
        (0xabef, 0x1357, 0xfba4, 0x2468),
        (0xabef, 0x1357, 0xfba4, 0x2468),
    ),
    "holdout": (
        (0x0000, 0xfba4, 0xffff, 0xabef),
        (0xefff, 0x5678, 0xffff, 0x1234),
        (0x0c09, 0x0000, 0xe8f3, 0xffff),
        (0xb7ce, 0xefff, 0x99ff, 0xffff),
        (0xfba4, 0x0c09, 0xabef, 0xe8f3),
        (0x5678, 0xb7ce, 0x1234, 0x99ff),
    ),
}


def pack(row0, row1, col0, col1):
    """Pack four 16-bit vectors with lane zero in each low nibble."""
    if any(not 0 <= vector < 1 << 16 for vector in (row0, row1, col0, col1)):
        raise ValueError("tile operand outside 16 bits")
    return row0 | row1 << 16 | col0 << 32 | col1 << 48


def sums(word):
    """Compute the four unsigned dot products in row-major order."""
    if not 0 <= word < 1 << 64:
        raise ValueError("tile input outside 64 bits")
    rows, cols = word & 0xffffffff, word >> 32
    return [
        sum(((rows >> (16*r + i)) & 15) * ((cols >> (16*c + i)) & 15)
            for i in range(0, 16, 4))
        for r in range(2) for c in range(2)
    ]


def tile(word):
    """Pack the four 10-bit sums with result (0, 0) in the low bits."""
    return sum(value << (10*i) for i, value in enumerate(sums(word)))


def stimuli():
    """Return consecutive launches and their four expected sums by burst."""
    bursts = {}
    seen = set()
    for role, vectors in BURSTS.items():
        words = [pack(*operands) for operands in vectors]
        if seen.intersection(words):
            raise ValueError(f"{role} shares a tile input with an earlier burst")
        seen.update(words)
        bursts[role] = [(word, sums(word)) for word in words]
    return bursts
