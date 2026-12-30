"""Do not round away regressions at threshold boundaries."""

from decimal import Decimal


def latency(
    base: float | None,
    target: float | None,
    threshold_pct: float,
    min_delta_ms: float,
    *,
    comparable: bool = True,
) -> dict:
    out = {
        "threshold_pct": threshold_pct,
        "min_delta_ms": min_delta_ms,
        "regressed": False,
        "delta_ms": None,
        "delta_pct": None,
        "trend": "unpaired",
    }
    if base is None or target is None:
        return out
    before = Decimal(str(base))
    delta = Decimal(str(target)) - before
    regressed = delta > Decimal(str(min_delta_ms)) and (
        delta * 100 > before * Decimal(str(threshold_pct))
    )
    pct = float(delta * 100 / before) if before else (0 if delta == 0 else None)
    if not comparable:
        trend = "incomparable"
        regressed = False
    elif delta == 0:
        trend = "equal"
    elif delta < 0:
        trend = "faster"
    elif not before:
        trend = "from_zero"
    else:
        trend = "slower" if regressed else "within_threshold"
    out.update(regressed=regressed, delta_ms=float(delta), delta_pct=pct, trend=trend)
    return out
