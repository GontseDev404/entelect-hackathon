from __future__ import annotations

from dataclasses import dataclass


@dataclass
class ScoreBreakdown:
    base_score: float
    fuel_bonus: float
    tyre_bonus: float
    final_score: float


def compute_score(
    *,
    level_number: int,
    time_reference_s: float,
    race_time_s: float,
    fuel_used_l: float,
    fuel_soft_cap_limit_l: float,
    tyre_degradation_sum: float,
    blowouts: int,
) -> ScoreBreakdown:
    if race_time_s <= 0:
        base_score = 0.0
    else:
        base_score = 500000.0 * ((time_reference_s / race_time_s) ** 3)

    fuel_bonus = 0.0
    if level_number >= 2 and fuel_soft_cap_limit_l > 0:
        ratio = fuel_used_l / fuel_soft_cap_limit_l
        fuel_bonus = -500000.0 * ((1.0 - ratio) ** 2) + 500000.0

    tyre_bonus = 0.0
    if level_number >= 4:
        tyre_bonus = 100000.0 * tyre_degradation_sum - 50000.0 * float(blowouts)

    final_score = base_score
    if level_number in (2, 3):
        final_score = base_score + fuel_bonus
    elif level_number >= 4:
        final_score = base_score + fuel_bonus + tyre_bonus

    return ScoreBreakdown(
        base_score=base_score,
        fuel_bonus=fuel_bonus,
        tyre_bonus=tyre_bonus,
        final_score=final_score,
    )

