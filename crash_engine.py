"""Pure logic for Crash: the random crash point and the multiplier curve.

No Discord and no database here, so it is easy to test. Multipliers are kept
as integer hundredths ("x100") to avoid float rounding: 2.37x is 237.
"""
import math
import random

HOUSE_EDGE = 0.03   # expected return of any cash-out strategy is 97%
MAX_X100 = 10_000   # 100.00x cap; anyone still aboard is paid out there
GROWTH = 0.09       # per second: ~2x at 7.7s, ~10x at 25.6s, 100x at 51s


def crash_point_from_uniform(u: float) -> int:
    """Map u in [0, 1) to a crash point, so that P(crash >= m) = 0.97 / m.

    Points are rounded down to the hundredth (so about 4% of rounds crash
    instantly at 1.00x) and capped at MAX_X100.
    """
    x100 = math.floor(100 * (1 - HOUSE_EDGE) / (1 - u))
    return max(100, min(MAX_X100, x100))


def crash_point_x100(rng: random.Random) -> int:
    return crash_point_from_uniform(rng.random())


def multiplier_x100(elapsed: float) -> int:
    """The multiplier `elapsed` seconds after launch (never above the cap)."""
    if elapsed <= 0:
        return 100
    return min(MAX_X100, math.floor(100 * math.exp(GROWTH * elapsed)))


def seconds_to(x100: int) -> float:
    """Seconds after launch at which the curve reaches `x100`."""
    if x100 <= 100:
        return 0.0
    return math.log(x100 / 100) / GROWTH + 1e-6  # nudge past float rounding


def payout(bet: int, x100: int) -> int:
    """Bullets paid for cashing `bet` out at `x100` (rounded down)."""
    return bet * x100 // 100


def fmt(x100: int) -> str:
    return f"{x100 // 100}.{x100 % 100:02d}x"
