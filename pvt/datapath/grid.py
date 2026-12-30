"""Replay the 100 ps source grid using the saved worst bounds per check."""

STEP, JITTER, DRIFT = 100, 5, 1000


def error(duration):
    """Round fractional drift up to the next whole picosecond."""
    return JITTER + (duration * DRIFT + 999_999) // 1_000_000


def grid(row):
    """Reconstruct the guarded sweep from the active constraints alone."""
    floor = max((row["setup_ps"] + 1) // 2, row["internal_ps"],
                row["pulse_min_period_ps"], row["directional_min_period_ps"])
    codes, margins = [], []
    for period in range(STEP, 25601, STEP):
        delta = error(period)
        half = period // 2
        short_half = half - error(half)
        slack = min(period - delta - floor, row["max_period_ps"] - period - delta,
                    2 * short_half - row["pulse_min_period_ps"])
        launch_slack = min(1000 * (short_half - delta) - row["launch_setup_fs"],
                           1000 * short_half - row["launch_hold_fs"])
        if slack >= 0 and launch_slack > 0 and not row["slew_or_cap_violations"]:
            codes.append(period)
            margins.append(min(1000 * slack, launch_slack))
    return dict(min_period_ps=floor, grid_ps=codes, margins_fs=margins,
                period_ps=codes[margins.index(max(margins))] if codes else None)
