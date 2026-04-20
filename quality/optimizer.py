from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from quality.validator import ValidationResult, validate_submission_data
from solver.core import LevelSpec, RaceSolver, SolverConfig


@dataclass
class OptimisationResult:
    submission: dict[str, Any]
    config: SolverConfig
    validation: ValidationResult
    evaluations: int


def _candidate_configs(level_number: int) -> list[SolverConfig]:
    base = SolverConfig()
    if level_number < 4:
        return [base]

    candidates: list[SolverConfig] = []
    for speed_scale in (0.95, 0.968, 0.972, 0.975, 0.977):
        candidates.append(
            SolverConfig(
                speed_scale=speed_scale,
                brake_scale=base.brake_scale,
                level_speed_factors=base.level_speed_factors,
                weather_speed_factors=base.weather_speed_factors,
                corner_safety_min=base.corner_safety_min,
                corner_safety_ratio=base.corner_safety_ratio,
                fuel_risk_laps=base.fuel_risk_laps,
                fuel_topup_laps_l23=base.fuel_topup_laps_l23,
                fuel_topup_laps_l4=base.fuel_topup_laps_l4,
                grip_gain_threshold_l3=base.grip_gain_threshold_l3,
                grip_gain_threshold_l4=base.grip_gain_threshold_l4,
                tyre_hard_stop_remaining=base.tyre_hard_stop_remaining,
                tyre_soft_stop_remaining=base.tyre_soft_stop_remaining,
                weather_transition_buffer_s=base.weather_transition_buffer_s,
                tyre_forecast_buffer_l4=base.tyre_forecast_buffer_l4,
            )
        )
    return candidates


def _objective(level_number: int, validation: ValidationResult) -> tuple[float, float, float, float]:
    return (
        validation.score.final_score,
        -float(validation.metrics.crashes),
        -float(validation.metrics.blowouts),
        -validation.metrics.race_time_s,
    )


def optimise_submission(level_data: dict[str, Any]) -> OptimisationResult:
    spec = LevelSpec.from_json(level_data)
    candidates = _candidate_configs(spec.level_number)

    best_submission: dict[str, Any] | None = None
    best_config: SolverConfig | None = None
    best_validation: ValidationResult | None = None
    best_key: tuple[float, float, float, float] | None = None
    evaluations = 0

    for config in candidates:
        submission = RaceSolver(spec, config=config).generate_submission()
        validation = validate_submission_data(level_data, submission)
        evaluations += 1

        if not validation.valid:
            continue

        # Maximise robustness-aware objective, then raw score, then race time.
        key = _objective(spec.level_number, validation)

        if best_key is None or key > best_key:
            best_key = key
            best_submission = submission
            best_config = config
            best_validation = validation

    if best_submission is None:
        # Fallback to baseline config and return its validation (even if invalid).
        fallback = RaceSolver(spec, config=SolverConfig()).generate_submission()
        fallback_validation = validate_submission_data(level_data, fallback)
        return OptimisationResult(
            submission=fallback,
            config=SolverConfig(),
            validation=fallback_validation,
            evaluations=evaluations + 1,
        )

    return OptimisationResult(
        submission=best_submission,
        config=best_config if best_config is not None else SolverConfig(),
        validation=best_validation if best_validation is not None else validate_submission_data(level_data, best_submission),
        evaluations=evaluations,
    )


def optimise_submission_from_file(level_path: str | Path) -> OptimisationResult:
    level_path = Path(level_path)
    with level_path.open("r", encoding="utf-8") as file:
        level_data = json.load(file)
    return optimise_submission(level_data)
