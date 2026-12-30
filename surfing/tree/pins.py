"""Calculate fixed timing-pin loads with the extracted sink metal grounded."""

from hashlib import sha256
import math
from pathlib import Path

SURF = Path(__file__).resolve().parents[1]


def metal_loads(masters=()):
    """Return fF incident on the timing terminal in each drawn data cell."""
    caps, digests = {}, {}
    sources = ["layout/raised.spice", "layout/support.spice", "drive/tx_layout.spice",
               "layout/fanout.spice", "layout/parity.spice"]
    if "wsbuf" in masters:
        sources.append("drive/wsbuf_raised.spice")
    if any("_x" in name and name.startswith(("sbuf", "sand", "sxor", "smaj")) for name in masters):
        sources.append("drive/sized.spice")
    for src in sources:
        raw = (SURF/src).read_bytes()
        digests[src] = sha256(raw).hexdigest()
        for block in raw.decode().split(".subckt ")[1:]:
            header, *lines = block.splitlines()
            name, *pins = header.split()
            if not {"fast", "launch"}.intersection(pins):
                continue
            pin = "fast" if "fast" in pins else "launch"
            values = []
            for line in lines:
                if not line.startswith("C"):
                    continue
                _, a, b, cap = line.split()
                if pin in (a, b):
                    if not cap.endswith("f"):
                        raise ValueError(f"unexpected capacitance units on {name}")
                    values.append(float(cap[:-1]))
            if name in caps or not values or not all(math.isfinite(c) and c > 0 for c in values):
                raise ValueError(f"invalid pin capacitance for {name}")
            caps[name] = round(sum(values), 6)
    return dict(incident_ff=caps, sha256=digests)
