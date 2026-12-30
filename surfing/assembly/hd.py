"""Prepare the HD masks and transistor descriptions for registered rows."""

from decimal import Decimal
from hashlib import sha256
from urllib.request import urlopen

from geometry import HD, HD_ROOT, HERE

REV = "9cb2d7cb8ed4619094263614039a61b6b2d22a88"
BASE = f"https://raw.githubusercontent.com/fossi-foundation/skywater-pdk-libs-sky130_fd_sc_hd/{REV}"


def verify(fetch=False):
    HD_ROOT.mkdir(parents=True,exist_ok=True)
    for line in (HERE/"hd.sha256").read_text().splitlines():
        checksum,name = line.split()
        path = HD_ROOT/name
        if fetch and not path.exists():
            family = name.removeprefix(HD).split("_")[0]
            with urlopen(f"{BASE}/cells/{family}/{name}",timeout=30) as response:
                data = response.read()
            if sha256(data).hexdigest()!=checksum:
                raise ValueError(f"Unexpected source for {name}")
            path.write_bytes(data)
        if not path.is_file() or sha256(path.read_bytes()).hexdigest()!=checksum:
            raise ValueError(f"Missing or changed {name}. Run python3 -B surfing/assembly/hd.py")


def schematics():
    """Convert the pinned library's scale factors to the custom cells' micrometres."""
    verify()
    cards = []
    for path in sorted(HD_ROOT.glob(HD+"*.spice")):
        for line in path.read_text().splitlines():
            if line.startswith(("X","x")):
                inst,d,g,s,b,model,w,l = line.split()
                sizes = [p[:2]+str(Decimal(p[2:-1])/1_000_000) for p in (w,l)]
                line = " ".join([inst,d,g,s,b,model,*sizes])
            cards.append(line)
    return "\n".join(cards)


def sites(rows,parts,sizes):
    """Cover empty HD sites. Prefer a tap every 20 sites where space permits."""
    used = set()
    for kind,x,y,_ in parts.values():
        if kind.startswith(HD):
            used.update((i,y) for i in range(x,x+sizes[kind][0],460))
    for y,(x,end,orient,h) in sorted(rows.items()):
        if h!=2720:
            continue
        last_tap = None
        for i in range(x,end,460):
            if (i,y) in used:
                continue
            at_edge = (i+460,y) in used or (i-460,y) in used or i+460==end
            tap = last_tap is None or i-last_tap>=20*460 or (at_edge and i-last_tap>=920)
            if tap:
                last_tap = i
            yield HD+("tapvpwrvgnd_1" if tap else "fill_1"),i,y,orient
        if last_tap is None:
            raise ValueError(f"No available well tap site in row at y={y}")


if __name__=="__main__":
    verify(fetch=True)
    print(f"Verified HD inputs in {HD_ROOT}")
