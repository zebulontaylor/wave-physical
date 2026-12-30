"""Fill vacant row sites without extending a well into a folded active row."""


def bridge(strips, occupied, original, *, stepped):
    """Work in nm. In stepped mode keep each occupied half-row exactly as drawn."""
    wide = strips.sized(635,0,2).sized(-635,0,2).merged()
    if not stepped:
        return wide,{}
    unused = wide-occupied
    candidate = (original+unused).merged()
    # One vacant 460 nm site between two facing steps would leave a narrow
    # well finger. Remove projections under 840 nm on the 5 nm drawing grid.
    joined = candidate.sized(-418,0,2).sized(418,0,2).merged()
    if not (original-joined).is_empty() or not ((joined-original)&occupied).is_empty():
        raise ValueError("Well fill changed a generated cell")
    return joined,{"occupied_nm2":occupied.area(),"original_nm2":original.area(),
                   "skipped_fingers_nm2":(candidate-joined).area(),
                   "avoided_fill_nm2":(wide-joined).area()}


def close_corners(mask):
    """Join isolated implant corners with one implant width of overlap on each side."""
    import pya
    patches = pya.Region()
    for error in mask.isolated_check(380).each():
        a,b = error.first,error.second
        # A check can truncate an edge between grid points. Only use the
        # nearest endpoints, which are original mask corners for a diagonal.
        u,v = min(((u,v) for u in (a.p1,a.p2) for v in (b.p1,b.p2)),
                  key=lambda p:(p[0]-p[1]).sq_length())
        if u.x==v.x or u.y==v.y or any(z%5 for z in (u.x,u.y,v.x,v.y)):
            raise ValueError(f"Unsupported implant gap {error}")
        patches.insert(pya.Box(u,v).enlarged(380))
    result = (mask+patches).merged()
    if not result.width_check(380).is_empty() or not result.isolated_check(380).is_empty():
        raise ValueError("Implant width or spacing after diagonal fill")
    return result,patches.merged().size()
