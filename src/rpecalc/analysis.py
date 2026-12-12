"""What the dashboard shows after a set: bar speed per rep and estimated RPE.

PLACEHOLDER. Real velocity estimation and the personalised RPE model don't
exist yet (they need real recordings first). Until then, ``analyse_set``
returns EXAMPLE numbers shaped like a real set, so the graphs can be
designed. Every result says ``"example": True``, and the dashboard labels
the graphs "Example data", so they're never mistaken for measurements.

When the real pipeline exists, replace the body of ``analyse_set`` and keep
its return shape; the dashboard won't need to change.
"""

from __future__ import annotations

import random

# Typical first-rep bar speeds (m/s) at a moderately heavy weight. Only used
# to make the example look believable.
TYPICAL_FIRST_REP_M_S = {"squat": 0.70, "bench": 0.55, "deadlift": 0.60}


def analyse_set(lift: str, reps: int | None, seed: str = "") -> dict:
    """Bar speed and estimated RPE for each rep of a set.

    Returns:
        {
          "example": True,             # False once this is real
          "velocity_m_s": [0.71, ...], # mean lifting speed of each rep
          "rpe": [6.0, ...],           # estimated RPE after each rep
          "estimated_rpe": 8.5,        # RPE for the whole set (the last rep's)
          "velocity_loss_pct": 24,     # drop in speed from first to last rep
        }

    ``seed`` keeps the example the same each time the same set is shown.
    """
    n = max(1, reps or 5)
    rng = random.Random(f"{lift}:{n}:{seed}")
    first = TYPICAL_FIRST_REP_M_S.get(lift, 0.6) + rng.uniform(-0.05, 0.05)

    # Speed fades slowly, then faster near the end of a hard set. Longer sets
    # lose more speed in total.
    total_loss = min(0.10 + 0.03 * n, 0.45)
    velocities, rpes = [], []
    for i in range(n):
        progress = i / (n - 1) if n > 1 else 0.0
        loss = total_loss * progress**1.5
        v = first * (1 - loss) + (rng.uniform(-0.015, 0.015) if i else 0.0)
        velocities.append(round(v, 2))

        # More speed lost = harder. Rounded to the nearest half point, like a
        # lifter would report it, and kept within RPE's 1-10 scale.
        rpe = 5.5 + 10 * (1 - v / first) + 0.5 * progress
        rpes.append(min(10.0, max(1.0, round(rpe * 2) / 2)))

    loss_pct = round(100 * (1 - velocities[-1] / velocities[0])) if n > 1 else 0
    return {
        "example": True,
        "velocity_m_s": velocities,
        "rpe": rpes,
        "estimated_rpe": rpes[-1],
        "velocity_loss_pct": loss_pct,
    }
