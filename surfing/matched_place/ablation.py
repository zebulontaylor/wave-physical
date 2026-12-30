"""Repeat the same placement search with the phase penalty disabled."""

from hashlib import sha256
import json

from surfing.grouping.group import Placement
from surfing.pre_rc.estimate import DEFAULT, estimate_net, predict
from .estimate import loading, phase
from .place import optimize
from .profile import BASE


def ablate():
    control = predict(BASE)["rc"]
    model = json.loads(DEFAULT.read_text())
    layout = Placement(BASE)
    optimize(layout, phase=0.)
    result = {n: estimate_net(layout, n, model)[0] for n in control}
    return dict(placement_tcl_sha256=sha256(layout.tcl().encode()).hexdigest(),
                projected_abs_residual_ps=phase(layout.graph, control, result),
                inset_fit=loading(result))


if __name__ == "__main__":
    print(json.dumps(ablate(), indent=2, sort_keys=True, allow_nan=False))
