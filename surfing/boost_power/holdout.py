"""Generate independent carry reversals and random products for a final dot check."""

from random import Random

SEED = 890415
TARGETS = (None, 512, 511, None, 511, 512, None, None)


def words():
    from surfing.rc_crosscheck import challenge

    draws = Random(SEED)
    seen = set(challenge.EXCLUDED)
    for word in challenge.words():
        seen.update((word & 65535, word >> 16))
    result = []
    for target in TARGETS:
        while True:
            word = draws.getrandbits(32)
            a, b = word & 65535, word >> 16
            if a == b or a in seen or b in seen:
                continue
            total = sum(((a >> k) & 15) * ((b >> k) & 15) for k in range(0, 16, 4))
            if target is None or target == total:
                seen.update((a, b))
                result.append(word)
                break
    return result
