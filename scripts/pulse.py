"""Convert OpenSTA clock pulse checks to a 50% duty cycle period bound."""

from decimal import Decimal
import math
import re


REFERENCE_PS = 10000
TOLERANCE_PS = Decimal("0.05")


def check_pulses(report, expected, uncertainty_ps, *, derated=False):
    """Require one high and one low width check at every mapped clock pin."""
    if not expected or uncertainty_ps < 0:
        raise ValueError(f"{report}: expected clock pins and nonnegative uncertainty")
    lines = report.read_text().strip().splitlines()
    if (len(lines) < 3 or lines[0].split() != ["Required", "Actual"]
            or lines[1].split() != ["Pin", "Width", "Width", "Slack"]
            or not re.fullmatch(r"-+", lines[2])):
        raise ValueError(f"{report}: invalid pulse width report header")

    checks = {}
    for line in lines[3:]:
        fields = line.split()
        if (len(fields) != 6 or fields[1] not in ("(high)", "(low)")
                or not all(re.fullmatch(r"-?\d+\.\d+", v) for v in fields[2:5])):
            raise ValueError(f"{report}: invalid pulse width row {line!r}")
        pin, polarity = fields[0], fields[1][1:-1]
        key = pin, polarity
        if pin not in expected or key in checks:
            raise ValueError(f"{report}: unexpected or duplicate {pin} {polarity}")
        required, actual, slack = (Decimal(v) * 1000 for v in fields[2:5])
        if (required <= 0 or actual <= 0 or abs(actual - required - slack) > TOLERANCE_PS
                or fields[5] != ("(MET)" if slack >= 0 else "(VIOLATED)")):
            raise ValueError(f"{report}: inconsistent pulse width check at {pin} {polarity}")
        checks[key] = required, actual, slack

    for pin in sorted(expected):
        for polarity in ("high", "low"):
            if (pin, polarity) not in checks:
                raise ValueError(f"{report}: missing {pin} {polarity}")
        period = checks[pin, "high"][1] + checks[pin, "low"][1]
        # The shortest high and low pulses use opposite early and late
        # derates for the same edge, so the two widths can sum to less.
        if (period > REFERENCE_PS + TOLERANCE_PS
                or (not derated and period < REFERENCE_PS - TOLERANCE_PS)):
            raise ValueError(f"{report}: unexpected reference period at {pin}")

    # Each source half-cycle shrinks by half the change in period. Slack
    # already accounts for unequal rising and falling clock path delays.
    pin, polarity = min(checks, key=lambda key: (checks[key][2], key))
    required, actual, slack = checks[pin, polarity]
    bound = math.ceil(REFERENCE_PS + 2 * (uncertainty_ps - slack))
    return dict(min_period_ps=bound, limiting_pin=pin, polarity=polarity,
                checks=len(checks), required_ps=float(required), actual_ps=float(actual),
                slack_ps=float(slack))
