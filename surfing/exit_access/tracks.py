"""Estimate straight M3 escape to an unblocked M4 track in SKY130 double rows."""

from bisect import bisect_left
from collections import defaultdict
from functools import lru_cache
from math import lcm

SITE = 460
M3 = 680
M4 = 920
PERIOD = 27140
FIRST = 10120 + PERIOD//2
PHASES = lcm(PERIOD,M4)//SITE
VIA_TO_STRIPE = 800 + 300 + 165  # stripe edge, M4 space, via3 upper enclosure
VIA_TO_PIN = 190 + 300 + 165     # via3 lower enclosure, M3 space, via2 cap


@lru_cache(maxsize=None)
def offsets(x):
    """Find the first clear vertical track on either side in the periodic interior."""
    def search(track,step):
        for _ in range(8):
            d = (track-FIRST)%(PERIOD//2)
            if min(d,PERIOD//2-d)>=VIA_TO_STRIPE:
                return track-x
            track += step
        raise ValueError("No unblocked M4 track found")
    left = (x-M4//2)//M4*M4+M4//2
    return search(left,-M4), search(left+M4,M4)


def limits(points):
    """Yield each pad with its closest different-net neighbours on the same M3 track."""
    rows = defaultdict(list)
    for name,(x,y,net) in points.items():
        rows[y].append((x,name,net))
    for row in rows.values():
        row.sort()
        for i,(x,name,net) in enumerate(row):
            left = next((row[j][0] for j in range(i-1,-1,-1) if row[j][2]!=net),None)
            right = next((row[j][0] for j in range(i+1,len(row)) if row[j][2]!=net),None)
            yield name,x,left,right


def options(points,stripes,die):
    """Count directions available before the next via cap. Ignore other signal wires."""
    tracks = [t for t in range(M4//2,die,M4) if all(abs(t-s)>=VIA_TO_STRIPE for s in stripes)]
    results = {}
    for name,x,left,right in limits(points):
        i = bisect_left(tracks,x)
        west = i>0 and (left is None or tracks[i-1]-left>=VIA_TO_PIN)
        east = i<len(tracks) and (right is None or right-tracks[i]>=VIA_TO_PIN)
        results[name] = int(west)+int(east)
    return results


def blocked(pins):
    """Count trapped pin phases across both M4 grid phases and every PDN offset."""
    score = 0
    for _,x,left,right in limits({key:(x,y,key) for key,(x,y) in pins.items()}):
        if left is None or right is None:
            continue
        for i in range(PHASES):
            west,east = offsets((x+i*SITE)%(PHASES*SITE))
            if x+west-left<VIA_TO_PIN and right-x-east<VIA_TO_PIN:
                score += 1
    return score
