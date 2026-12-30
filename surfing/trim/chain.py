"""Set the drive of tapered timing pairs after the two launch pairs."""

from surfing.pulses.sizing import tapered

WIDTHS = {"w0.85": .85, "w0.95": .95, "w1.15": 1.15}


def apply_trim(d, code):
    """Return a connected design with a fixed NMOS width in µm, e.g. w0.95."""
    wn = WIDTHS[code]
    deck = d["deck"]
    for k, taps in enumerate(d["pins"]["spines"]):
        prefix = f"b{k}_"
        original = tapered(len(taps), prefix=prefix, wn=1.15)
        if deck.count(original) != 1:
            raise ValueError(f"Missing original tapered spine {k}")
        deck = deck.replace(original, tapered(len(taps), prefix=prefix, wn=wn))
    return dict(d, deck=deck, wn=wn)
