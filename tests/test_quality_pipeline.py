from __future__ import annotations

import json
import unittest
from pathlib import Path

from quality.optimizer import optimise_submission_from_file
from quality.scoring import compute_score
from quality.validator import WeatherTimeline, validate_submission_data
from solver.core import build_submission


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures" / "levels"


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


class QualityPipelineTests(unittest.TestCase):
    def test_baseline_submissions_validate_for_all_levels(self) -> None:
        for name in ("1.json", "2.json", "3.json", "4.json"):
            level_path = FIXTURES / name
            level_data = _load_json(level_path)
            submission = build_submission(str(level_path))
            result = validate_submission_data(level_data, submission)
            self.assertTrue(result.valid, msg=f"{name} failed validation: {result.errors}")
            self.assertGreater(result.metrics.race_time_s, 0.0)

    def test_optimizer_is_deterministic_level4(self) -> None:
        level_path = FIXTURES / "4.json"
        first = optimise_submission_from_file(level_path)
        second = optimise_submission_from_file(level_path)
        self.assertTrue(first.validation.valid, msg=f"first invalid: {first.validation.errors}")
        self.assertTrue(second.validation.valid, msg=f"second invalid: {second.validation.errors}")

        left = json.dumps(first.submission, sort_keys=True, separators=(",", ":"))
        right = json.dumps(second.submission, sort_keys=True, separators=(",", ":"))
        self.assertEqual(left, right)

    def test_soft_cap_boundary_scoring(self) -> None:
        score = compute_score(
            level_number=2,
            time_reference_s=100.0,
            race_time_s=100.0,
            fuel_used_l=200.0,
            fuel_soft_cap_limit_l=200.0,
            tyre_degradation_sum=0.0,
            blowouts=0,
        )
        self.assertAlmostEqual(score.base_score, 500000.0, places=6)
        self.assertAlmostEqual(score.fuel_bonus, 500000.0, places=6)
        self.assertAlmostEqual(score.final_score, 1000000.0, places=6)

    def test_weather_wraparound(self) -> None:
        timeline = WeatherTimeline(
            conditions=[
                {"id": 1, "condition": "dry", "duration_s": 10.0, "acceleration_multiplier": 1.0, "deceleration_multiplier": 1.0},
                {"id": 2, "condition": "heavy_rain", "duration_s": 10.0, "acceleration_multiplier": 0.7, "deceleration_multiplier": 0.7},
            ],
            start_id=1,
        )
        self.assertEqual(timeline.at(5.0).condition, "dry")
        self.assertEqual(timeline.at(15.0).condition, "heavy_rain")
        self.assertEqual(timeline.at(25.0).condition, "dry")

    def test_near_zero_tyre_life_triggers_blowout(self) -> None:
        level = {
            "car": {
                "max_speed_m/s": 80,
                "accel_m/se2": 10,
                "brake_m/se2": 20,
                "limp_constant_m/s": 20,
                "crawl_constant_m/s": 10,
                "fuel_tank_capacity_l": 100.0,
                "initial_fuel_l": 100.0,
                "fuel_consumption_l/m": 0.0005,
            },
            "race": {
                "name": "Entelect GP Level 4",
                "laps": 1,
                "base_pit_stop_time_s": 20.0,
                "pit_tyre_swap_time_s": 3.0,
                "pit_refuel_rate_l/s": 5.0,
                "corner_crash_penalty_s": 10.0,
                "pit_exit_speed_m/s": 20.0,
                "fuel_soft_cap_limit_l": 9999.0,
                "starting_weather_condition_id": 1,
                "time_reference_s": 100.0,
            },
            "track": {
                "segments": [
                    {"id": 1, "type": "straight", "length_m": 1000},
                    {"id": 2, "type": "corner", "radius_m": 30, "length_m": 100},
                ]
            },
            "tyres": {
                "properties": {
                    "Soft": {
                        "life_span": 0.01,
                        "dry_friction_multiplier": 1.18,
                        "cold_friction_multiplier": 1.00,
                        "light_rain_friction_multiplier": 0.92,
                        "heavy_rain_friction_multiplier": 0.80,
                        "dry_degradation": 0.20,
                        "cold_degradation": 0.20,
                        "light_rain_degradation": 0.20,
                        "heavy_rain_degradation": 0.20,
                    }
                }
            },
            "available_sets": [{"ids": [1], "compound": "Soft"}],
            "weather": {"conditions": [{"id": 1, "condition": "dry", "duration_s": 1000.0, "acceleration_multiplier": 1, "deceleration_multiplier": 1}]},
        }
        submission = {
            "initial_tyre_id": 1,
            "laps": [
                {
                    "lap": 1,
                    "segments": [
                        {"id": 1, "type": "straight", "target_m/s": 80, "brake_start_m_before_next": 50},
                        {"id": 2, "type": "corner"},
                    ],
                    "pit": {"enter": False},
                }
            ],
        }
        result = validate_submission_data(level, submission)
        self.assertTrue(result.valid, msg=result.errors)
        self.assertGreaterEqual(result.metrics.blowouts, 1)

    def test_low_fuel_pit_decision_exists(self) -> None:
        level_path = FIXTURES / "2.json"
        submission = build_submission(str(level_path))
        pit_count = sum(1 for lap in submission["laps"] if lap.get("pit", {}).get("enter"))
        self.assertGreater(pit_count, 0)


if __name__ == "__main__":
    unittest.main()

