"""Eight disjoint folded-dot inputs for a fixed 680 ps clock and 2,000 ps read."""

from random import Random

PERIOD = 680
READ = 2000
SEED = 6802003
TARGETS = (None, 511, 512, None, None, 512, 511, None)
WORDS = (0x0D476F0B, 0xBD9FFA99, 0xA8DCFEAA, 0x88C41D76,
         0x0E57404F, 0xEFCEBC95, 0xF1E8EFDD, 0x83B94C3B)
EXCLUDED = {0, 0xffff, 0x0c09, 0xe8f3, 0xb7ce, 0x99ff, 0xfba4, 0xabef,
            0x14ff, 0x1fff, 0x24ff, 0x3f47, 0x1cde, 0x4683, 0xf17b}


def generate():
    """Reproduce the chosen vectors by rejection sampling before simulation."""
    source = Random(SEED)
    used = set(EXCLUDED)
    for target in TARGETS:
        while True:
            word = source.getrandbits(32)
            a, b = word & 65535, word >> 16
            if a == b or a in used or b in used:
                continue
            if target is not None and sum(((a >> k) & 15)*((b >> k) & 15)
                                          for k in range(0, 16, 4)) != target:
                continue
            used.update((a, b))
            yield word
            break


def words():
    return list(WORDS)


def tile_words():
    """Use the original dot on row and column zero, offset the other pair by three."""
    return [(a & 65535) | (b & 65535) << 16 | (a >> 16) << 32 | (b >> 16) << 48
            for a, b in zip(WORDS, WORDS[3:]+WORDS[:3])]
