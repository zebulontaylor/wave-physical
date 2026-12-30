"""Build small dual-rail elements from the shared evaluation stacks."""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
SURF = HERE.parent
BUILD = SURF.parent/"build/surfing/lean"
sys.path.insert(0, str(SURF.parent))

from surfing import sweep
from surfing.tile.shared import stage


def library(keep=1.4, boost=.8, drive=1, pair=1.5, buf=None):
    base = (SURF/"cells/dual.spice").read_text()
    stacks = base[base.index(".subckt spair"):].replace("w=1.5", f"w={pair:g}")
    if buf:
        for port in "tf":
            stacks = stacks.replace(f"g{port} a{port} a{port} spair", f"g{port} a{port} 0 ndev w={buf:g}")
    rail = (HERE/"rail.spice").read_text()
    rail = rail.replace("w=1.4", f"w={keep:g}").replace("w=0.8", f"w={boost:g}")
    rail = rail.replace("wn=1", f"wn={drive:g}")
    return rail+"\n"+stacks


def cells(keep=1.2, parity=.8, buf=1, short=False, boost=.8, drive=1, pair=1.5, drawn=None):
    if drawn:
        from surfing.layout.deck import shared
        view = (SURF/"dense"/f"{drawn}.spice").read_text()
        return {"dual.spice": shared(view), "keeper.spice":"* sxor3 is in dual.spice.\n"}
    dual = library(keep, boost, drive, pair, buf)
    keeper = (SURF/"fused/keeper.spice").read_text()
    if parity != keep:
        head = library(parity, boost, drive, pair).split(".subckt spair")[0]
        keeper = (head+keeper).replace(" srail", " srail3")
    if short:
        # A single false input determines the result regardless of the other rail.
        old = "X00 gf af bf spair\nX01 gf af bt spair\nX10 gf at bf spair"
        if dual.count(old) != 1:
            raise ValueError("Changed AND network")
        dual = dual.replace(old, "Xa gf af 0 ndev w=1\nXb gf bf 0 ndev w=1")
    return {"dual.spice": dual, "keeper.spice": keeper}


PROFILES = {"primary": dict(keep=1.4, parity=1.4, buf=None),
            "single": {}, "short": dict(short=True),
            "strong": dict(short=True, parity=1.2), "joined": dict(short=True, parity=1.2),
            "inset": dict(short=True, parity=1.2), "inset_gds": dict(drawn="inset"),
            "strong_gds": dict(drawn="strong"), "joined_gds": dict(drawn="joined"),
            "single_gds": dict(drawn="single"), "short_gds": dict(drawn="short")}
