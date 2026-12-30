"""Expand the compiler examples with complementary training and fresh evaluation operands."""

from argparse import ArgumentParser
from pathlib import Path
from random import Random
from runpy import run_path

EXAMPLES = Path(__file__).resolve().parents[3] / "wave-eda/surfing/lower/examples.py"


def encode(words, width, bits, reference):
    return "".join(
        f"{word:0{(width + 3) // 4}x} {reference(word):0{(bits + 3) // 4}x}\n" for word in words
    )


def vectors(top):
    """Toggle every input in both directions in training and reserve eight unseen words."""
    width, bits, reference, train, prior = run_path(str(EXAMPLES))["BURSTS"][top]
    mask = (1 << width) - 1
    stripe = sum(1 << i for i in range(width) if i % 4 < 2)
    training = train + [mask, 0, mask, stripe, stripe ^ mask, stripe]
    seen = set(training + prior)
    fresh = []
    random = Random(713)
    for _ in range(4):
        word = random.getrandbits(width)
        while word in seen or word ^ mask in seen:
            word = random.getrandbits(width)
        pair = [word, word ^ mask]
        fresh.extend(pair)
        seen.update(pair)

    return encode(training, width, bits, reference), encode(fresh, width, bits, reference)


def both_edges(words, width):
    """Require a rising and a falling transition per bit between consecutive words."""
    up, down = 0, 0
    for a, b in zip(words, words[1:]):
        up |= b & ~a
        down |= a & ~b
    return up == down == (1 << width) - 1


def transitions(top):
    """Reserve eight more words by reference switching activity alone."""
    width, bits, reference, _, prior = run_path(str(EXAMPLES))["BURSTS"][top]
    train, fresh = vectors(top)
    seen = set(prior) | {int(line.split()[0], 16) for line in (train + fresh).splitlines()}
    random = Random(821)
    best, selected = (), None
    for _ in range(2048):
        words = [random.getrandbits(width) for _ in range(8)]
        if len(set(words) - seen) != 8 or not both_edges(words, width):
            continue
        outputs = [reference(w) for w in words]
        if not both_edges(outputs, bits):
            continue
        changes = [(a ^ b).bit_count() for a, b in zip(outputs, outputs[1:])]
        score = (sum(n > 0 for n in changes), sum(changes), max(changes))
        if score > best:
            best, selected = score, words
    if selected is None:
        raise ValueError("no disjoint burst with both transitions on every input and output")
    return encode(selected, width, bits, reference)


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("top", choices=sorted(run_path(str(EXAMPLES))["BURSTS"]))
    p.add_argument("work", type=Path)
    a = p.parse_args()
    a.work.mkdir(parents=True)
    train, holdout = vectors(a.top)
    (a.work / "train.hex").write_text(train)
    (a.work / "holdout.hex").write_text(holdout)
    (a.work / "transitions.hex").write_text(transitions(a.top))
