from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from typing import Any

from quality.scoring import ScoreBreakdown, compute_score

GRAVITY = 9.8
K_STRAIGHT = 0.0000166
K_BRAKING = 0.0398
K_CORNER = 0.000265
FUEL_DRAG_RATE = 0.0000000015

BASE_FRICTION = {
    "Soft": 1.8,
    "Medium": 1.7,
    "Hard": 1.6,
    "Intermediate": 1.2,
    "Wet": 1.1,
}

WEATHER_TO_FRICTION_KEY = {
    "dry": "dry_friction_multiplier",
    "cold": "cold_friction_multiplier",
    "light_rain": "light_rain_friction_multiplier",
    "heavy_rain": "heavy_rain_friction_multiplier",
}

WEATHER_TO_DEGRADE_KEY = {
    "dry": "dry_degradation",
    "cold": "cold_degradation",
    "light_rain": "light_rain_degradation",
    "heavy_rain": "heavy_rain_degradation",
}


def _num(node: dict[str, Any], *keys: str, default: float = 0.0) -> float:
    for key in keys:
        if key in node and node[key] is not None:
            return float(node[key])
    return float(default)


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _safe_sqrt(value: float) -> float:
    return math.sqrt(value) if value > 0 else 0.0


@dataclass
class ValidationMetrics:
    race_time_s: float = 0.0
    fuel_used_l: float = 0.0
    fuel_remaining_l: float = 0.0
    tyre_degradation_sum: float = 0.0
    crashes: int = 0
    blowouts: int = 0
    pit_stops: int = 0
    refueled_l: float = 0.0


@dataclass
class ValidationResult:
    valid: bool
    errors: list[str]
    warnings: list[str]
    metrics: ValidationMetrics
    score: ScoreBreakdown


@dataclass
class _WeatherCondition:
    id: int
    condition: str
    duration_s: float
    acceleration_multiplier: float
    deceleration_multiplier: float


class WeatherTimeline:
    def __init__(self, conditions: list[dict[str, Any]], start_id: int) -> None:
        parsed: list[_WeatherCondition] = []
        for item in conditions:
            parsed.append(
                _WeatherCondition(
                    id=int(item.get("id", 0)),
                    condition=str(item.get("condition", "dry")),
                    duration_s=float(item.get("duration_s", 0.0)),
                    acceleration_multiplier=float(item.get("acceleration_multiplier", 1.0)),
                    deceleration_multiplier=float(item.get("deceleration_multiplier", 1.0)),
                )
            )

        if not parsed:
            parsed = [
                _WeatherCondition(
                    id=1,
                    condition="dry",
                    duration_s=10_000_000.0,
                    acceleration_multiplier=1.0,
                    deceleration_multiplier=1.0,
                )
            ]

        self.conditions = parsed
        self.total_duration = sum(max(0.0, item.duration_s) for item in parsed)
        index_by_id = {item.id: idx for idx, item in enumerate(parsed)}
        self.start_index = index_by_id.get(start_id, 0)

    def at(self, race_time_s: float) -> _WeatherCondition:
        if len(self.conditions) == 1:
            return self.conditions[0]
        if self.total_duration <= 0:
            return self.conditions[self.start_index]

        elapsed = race_time_s % self.total_duration
        idx = self.start_index
        while True:
            condition = self.conditions[idx]
            if elapsed < condition.duration_s:
                return condition
            elapsed -= condition.duration_s
            idx = (idx + 1) % len(self.conditions)


@dataclass
class _RuntimeState:
    speed_mps: float = 0.0
    fuel_l: float = 0.0
    current_tyre_id: int = 0
    tyre_degradation: dict[int, float] = field(default_factory=dict)
    limp_mode: bool = False
    limp_reason: str | None = None
    crawl_mode: bool = False
    race_time_s: float = 0.0
    crashes: int = 0
    blowouts: int = 0
    fuel_used_l: float = 0.0
    total_refueled_l: float = 0.0
    pit_stops: int = 0


def _level_number(level_data: dict[str, Any]) -> int:
    race_name = str(level_data.get("race", {}).get("name", ""))
    match = re.search(r"Level\s+(\d+)", race_name)
    return int(match.group(1)) if match else 1


def _supports_fuel(level_number: int) -> bool:
    return level_number >= 2


def _supports_weather(level_number: int) -> bool:
    return level_number >= 3


def _supports_degradation(level_number: int) -> bool:
    return level_number >= 4


def _fuel_use(base_rate: float, supports_fuel: bool, vi: float, vf: float, distance: float) -> float:
    if not supports_fuel:
        return 0.0
    avg_speed = (vi + vf) / 2.0
    return (base_rate + FUEL_DRAG_RATE * avg_speed * avg_speed) * distance


def _consume_fuel(state: _RuntimeState, amount_l: float) -> None:
    if amount_l <= 0:
        return
    state.fuel_l -= amount_l
    state.fuel_used_l += amount_l
    if state.fuel_l <= 0:
        state.fuel_l = 0.0
        state.limp_mode = True
        state.limp_reason = "fuel"


def _current_tyre_friction(
    *,
    tyre_properties: dict[str, dict[str, float]],
    tyre_id_to_compound: dict[int, str],
    state: _RuntimeState,
    weather_name: str,
    supports_degradation: bool,
) -> float:
    compound = tyre_id_to_compound[state.current_tyre_id]
    base = BASE_FRICTION.get(compound, 1.0)
    weather_key = WEATHER_TO_FRICTION_KEY.get(weather_name, "dry_friction_multiplier")
    weather_mul = float(tyre_properties.get(compound, {}).get(weather_key, 1.0))
    degradation = state.tyre_degradation.get(state.current_tyre_id, 0.0) if supports_degradation else 0.0
    return max(0.05, (base - degradation) * weather_mul)


def _apply_straight_degradation(
    *,
    tyre_properties: dict[str, dict[str, float]],
    tyre_id_to_compound: dict[int, str],
    state: _RuntimeState,
    weather_name: str,
    distance: float,
    speed_before_brake: float,
    speed_after_brake: float,
) -> None:
    compound = tyre_id_to_compound[state.current_tyre_id]
    rate_key = WEATHER_TO_DEGRADE_KEY.get(weather_name, "dry_degradation")
    rate = float(tyre_properties.get(compound, {}).get(rate_key, 0.1))
    straight_deg = rate * distance * K_STRAIGHT
    braking_deg = max(
        0.0,
        ((speed_before_brake / 100.0) ** 2 - (speed_after_brake / 100.0) ** 2) * K_BRAKING * rate,
    )
    state.tyre_degradation[state.current_tyre_id] = state.tyre_degradation.get(state.current_tyre_id, 0.0) + straight_deg + braking_deg


def _apply_corner_degradation(
    *,
    tyre_properties: dict[str, dict[str, float]],
    tyre_id_to_compound: dict[int, str],
    state: _RuntimeState,
    weather_name: str,
    speed_mps: float,
    radius_m: float,
) -> None:
    compound = tyre_id_to_compound[state.current_tyre_id]
    rate_key = WEATHER_TO_DEGRADE_KEY.get(weather_name, "dry_degradation")
    rate = float(tyre_properties.get(compound, {}).get(rate_key, 0.1))
    deg = K_CORNER * (speed_mps * speed_mps) / max(radius_m, 1.0) * rate
    state.tyre_degradation[state.current_tyre_id] = state.tyre_degradation.get(state.current_tyre_id, 0.0) + deg


def _check_blowout(
    *,
    tyre_properties: dict[str, dict[str, float]],
    tyre_id_to_compound: dict[int, str],
    state: _RuntimeState,
) -> None:
    compound = tyre_id_to_compound[state.current_tyre_id]
    life_span = float(tyre_properties.get(compound, {}).get("life_span", 1.0))
    if state.tyre_degradation.get(state.current_tyre_id, 0.0) >= life_span and not state.limp_mode:
        state.blowouts += 1
        state.limp_mode = True
        state.limp_reason = "tyre"


def validate_submission_data(level_data: dict[str, Any], submission: dict[str, Any]) -> ValidationResult:
    errors: list[str] = []
    warnings: list[str] = []

    car = level_data.get("car", {})
    race = level_data.get("race", {})
    track = level_data.get("track", {})
    tyres = level_data.get("tyres", {}).get("properties", {})
    available_sets = level_data.get("available_sets", [])
    weather_raw = level_data.get("weather", {}).get("conditions", [])

    level_number = _level_number(level_data)
    supports_fuel = _supports_fuel(level_number)
    supports_weather = _supports_weather(level_number)
    supports_degradation = _supports_degradation(level_number)

    max_speed = _num(car, "max_speed_m/s")
    accel = _num(car, "accel_m/se2", "accel_m/s2")
    brake = _num(car, "brake_m/se2", "brake_m/s2")
    limp_speed = _num(car, "limp_constant_m/s")
    crawl_speed = _num(car, "crawl_constant_m/s")
    fuel_tank_capacity = _num(car, "fuel_tank_capacity_l")
    initial_fuel = _num(car, "initial_fuel_l")
    fuel_base_rate = _num(car, "fuel_consumption_l/m", default=0.0005)

    total_laps = int(race.get("laps", 0))
    pit_base_time = _num(race, "base_pit_stop_time_s")
    pit_tyre_swap_time = _num(race, "pit_tyre_swap_time_s")
    pit_refuel_rate = _num(race, "pit_refuel_rate_l/s")
    pit_exit_speed = _num(race, "pit_exit_speed_m/s")
    crash_penalty = _num(race, "corner_crash_penalty_s")
    time_reference = _num(race, "time_reference_s", default=1.0)
    fuel_soft_cap = _num(race, "fuel_soft_cap_limit_l", "fuel_soft_cap_limit", default=9999.0)
    starting_weather_id = int(race.get("starting_weather_condition_id", 1))

    track_segments = list(track.get("segments", []))
    if total_laps <= 0 or not track_segments:
        errors.append("Level data is invalid (missing laps or track segments).")

    tyre_id_to_compound: dict[int, str] = {}
    for entry in available_sets:
        compound = str(entry.get("compound"))
        for tyre_id in entry.get("ids", []):
            tyre_id_to_compound[int(tyre_id)] = compound

    if "initial_tyre_id" not in submission:
        errors.append("Submission is missing 'initial_tyre_id'.")
    initial_tyre_id = int(submission.get("initial_tyre_id", 0))
    if initial_tyre_id not in tyre_id_to_compound:
        errors.append(f"Initial tyre id {initial_tyre_id} is not in available sets.")

    timeline = WeatherTimeline(weather_raw if supports_weather else [], starting_weather_id)

    laps = submission.get("laps", [])
    if not isinstance(laps, list):
        errors.append("Submission 'laps' must be a list.")
        laps = []
    if len(laps) != total_laps:
        errors.append(f"Submission laps length {len(laps)} does not match expected {total_laps}.")

    state = _RuntimeState(
        speed_mps=0.0,
        fuel_l=initial_fuel if supports_fuel else fuel_tank_capacity,
        current_tyre_id=initial_tyre_id if initial_tyre_id in tyre_id_to_compound else next(iter(tyre_id_to_compound), 0),
        tyre_degradation={tyre_id: 0.0 for tyre_id in tyre_id_to_compound},
    )

    for lap_index in range(min(len(laps), total_laps)):
        lap_data = laps[lap_index]
        if not isinstance(lap_data, dict):
            errors.append(f"Lap {lap_index + 1} is not an object.")
            continue

        lap_number = int(lap_data.get("lap", lap_index + 1))
        if lap_number != lap_index + 1:
            warnings.append(f"Lap index mismatch at position {lap_index + 1} (found lap={lap_number}).")

        segments = lap_data.get("segments", [])
        if not isinstance(segments, list):
            errors.append(f"Lap {lap_index + 1} segments must be a list.")
            continue
        if len(segments) != len(track_segments):
            errors.append(
                f"Lap {lap_index + 1}: segment count {len(segments)} does not match track count {len(track_segments)}."
            )
            continue

        for seg_idx, (seg_def, seg_action) in enumerate(zip(track_segments, segments)):
            if not isinstance(seg_action, dict):
                errors.append(f"Lap {lap_index + 1}, segment {seg_idx + 1}: action must be an object.")
                continue

            seg_id = int(seg_def.get("id", -1))
            seg_type = str(seg_def.get("type"))
            length = float(seg_def.get("length_m", 0.0))
            radius = float(seg_def.get("radius_m", 1.0)) if "radius_m" in seg_def else 1.0

            if int(seg_action.get("id", -999999)) != seg_id:
                errors.append(f"Lap {lap_index + 1}, segment {seg_idx + 1}: id mismatch.")
            if str(seg_action.get("type")) != seg_type:
                errors.append(f"Lap {lap_index + 1}, segment {seg_id}: type mismatch.")

            weather = timeline.at(state.race_time_s) if supports_weather else timeline.at(0.0)
            accel_mul = weather.acceleration_multiplier if supports_weather else 1.0
            brake_mul = weather.deceleration_multiplier if supports_weather else 1.0

            if seg_type == "straight":
                if "target_m/s" not in seg_action or "brake_start_m_before_next" not in seg_action:
                    errors.append(f"Lap {lap_index + 1}, segment {seg_id}: straight missing required fields.")
                    continue

                target_speed = float(seg_action.get("target_m/s", 0.0))
                brake_distance = float(seg_action.get("brake_start_m_before_next", 0.0))
                if target_speed < 0 or target_speed > max_speed + 1e-9:
                    errors.append(f"Lap {lap_index + 1}, segment {seg_id}: target speed out of bounds.")
                if brake_distance < 0 or brake_distance > length + 1e-9:
                    errors.append(f"Lap {lap_index + 1}, segment {seg_id}: brake start distance out of bounds.")

                initial_speed = max(state.speed_mps, crawl_speed if state.crawl_mode else 0.0)
                state.crawl_mode = False

                if state.limp_mode:
                    straight_speed = max(limp_speed, crawl_speed)
                    state.race_time_s += length / max(straight_speed, 0.1)
                    _consume_fuel(state, _fuel_use(fuel_base_rate, supports_fuel, initial_speed, straight_speed, length))
                    if supports_degradation:
                        _apply_straight_degradation(
                            tyre_properties=tyres,
                            tyre_id_to_compound=tyre_id_to_compound,
                            state=state,
                            weather_name=weather.condition,
                            distance=length,
                            speed_before_brake=straight_speed,
                            speed_after_brake=straight_speed,
                        )
                    state.speed_mps = straight_speed
                else:
                    target_speed = _clamp(target_speed, crawl_speed, max_speed)
                    brake_distance = _clamp(brake_distance, 0.0, length)
                    pre_brake = max(0.0, length - brake_distance)
                    effective_accel = max(0.1, accel * accel_mul)
                    effective_brake = max(0.1, brake * brake_mul)

                    speed_before_brake = initial_speed
                    elapsed = 0.0

                    if target_speed > initial_speed and pre_brake > 0:
                        dist_to_target = max(0.0, (target_speed * target_speed - initial_speed * initial_speed) / (2.0 * effective_accel))
                        if dist_to_target >= pre_brake:
                            speed_before_brake = _safe_sqrt(initial_speed * initial_speed + 2.0 * effective_accel * pre_brake)
                            elapsed += (speed_before_brake - initial_speed) / effective_accel
                        else:
                            speed_before_brake = target_speed
                            elapsed += (target_speed - initial_speed) / effective_accel
                            cruise_distance = pre_brake - dist_to_target
                            elapsed += cruise_distance / max(target_speed, 0.1)
                    else:
                        speed_before_brake = initial_speed
                        if pre_brake > 0:
                            elapsed += pre_brake / max(speed_before_brake, 0.1)

                    if brake_distance > 0:
                        final_sq = max(0.0, speed_before_brake * speed_before_brake - 2.0 * effective_brake * brake_distance)
                        speed_after_brake = max(crawl_speed, _safe_sqrt(final_sq))
                        if speed_before_brake > speed_after_brake:
                            elapsed += (speed_before_brake - speed_after_brake) / effective_brake
                        else:
                            elapsed += brake_distance / max(speed_after_brake, 0.1)
                    else:
                        speed_after_brake = speed_before_brake

                    state.race_time_s += elapsed
                    _consume_fuel(state, _fuel_use(fuel_base_rate, supports_fuel, initial_speed, speed_after_brake, length))
                    if supports_degradation:
                        _apply_straight_degradation(
                            tyre_properties=tyres,
                            tyre_id_to_compound=tyre_id_to_compound,
                            state=state,
                            weather_name=weather.condition,
                            distance=length,
                            speed_before_brake=speed_before_brake,
                            speed_after_brake=speed_after_brake,
                        )
                    state.speed_mps = speed_after_brake

            else:  # corner
                if state.limp_mode:
                    corner_speed = max(limp_speed, crawl_speed)
                    state.race_time_s += length / max(corner_speed, 0.1)
                    _consume_fuel(state, _fuel_use(fuel_base_rate, supports_fuel, corner_speed, corner_speed, length))
                    if supports_degradation:
                        _apply_corner_degradation(
                            tyre_properties=tyres,
                            tyre_id_to_compound=tyre_id_to_compound,
                            state=state,
                            weather_name=weather.condition,
                            speed_mps=corner_speed,
                            radius_m=radius,
                        )
                    state.speed_mps = corner_speed
                else:
                    entry_speed = max(state.speed_mps, crawl_speed)
                    crashed = False
                    if state.crawl_mode:
                        corner_speed = crawl_speed
                    else:
                        friction = _current_tyre_friction(
                            tyre_properties=tyres,
                            tyre_id_to_compound=tyre_id_to_compound,
                            state=state,
                            weather_name=weather.condition,
                            supports_degradation=supports_degradation,
                        )
                        max_corner_speed = _safe_sqrt(friction * GRAVITY * radius) + crawl_speed
                        crashed = entry_speed > max_corner_speed
                        corner_speed = crawl_speed if crashed else entry_speed

                    if crashed:
                        state.crashes += 1
                        state.crawl_mode = True
                        state.race_time_s += crash_penalty
                        if supports_degradation:
                            state.tyre_degradation[state.current_tyre_id] = (
                                state.tyre_degradation.get(state.current_tyre_id, 0.0) + 0.1
                            )

                    state.race_time_s += length / max(corner_speed, 0.1)
                    _consume_fuel(state, _fuel_use(fuel_base_rate, supports_fuel, corner_speed, corner_speed, length))
                    if supports_degradation:
                        _apply_corner_degradation(
                            tyre_properties=tyres,
                            tyre_id_to_compound=tyre_id_to_compound,
                            state=state,
                            weather_name=weather.condition,
                            speed_mps=corner_speed,
                            radius_m=radius,
                        )
                    state.speed_mps = corner_speed

            if supports_degradation:
                _check_blowout(
                    tyre_properties=tyres,
                    tyre_id_to_compound=tyre_id_to_compound,
                    state=state,
                )

        pit_data = lap_data.get("pit", {"enter": False})
        if isinstance(pit_data, dict) and pit_data.get("enter", False):
            state.pit_stops += 1
            tyre_change_set_id = pit_data.get("tyre_change_set_id")
            refuel_l = float(pit_data.get("fuel_refuel_amount_l", 0.0))
            if refuel_l < 0:
                errors.append(f"Lap {lap_index + 1}: pit refuel amount cannot be negative.")
                refuel_l = 0.0

            do_tyre_change = False
            if tyre_change_set_id is not None:
                tyre_change_set_id = int(tyre_change_set_id)
                if tyre_change_set_id not in tyre_id_to_compound:
                    errors.append(f"Lap {lap_index + 1}: invalid tyre_change_set_id {tyre_change_set_id}.")
                elif tyre_change_set_id != state.current_tyre_id:
                    do_tyre_change = True

            pit_time = pit_base_time
            if do_tyre_change:
                pit_time += pit_tyre_swap_time
            if refuel_l > 0:
                if pit_refuel_rate <= 0:
                    errors.append("Pit refuel rate must be > 0 when refuelling.")
                else:
                    pit_time += refuel_l / pit_refuel_rate
            state.race_time_s += pit_time

            if do_tyre_change:
                state.current_tyre_id = int(tyre_change_set_id)
                if state.limp_reason in {None, "tyre"}:
                    state.limp_mode = False
                    state.limp_reason = None

            if refuel_l > 0:
                if supports_fuel:
                    actual_refuel = min(refuel_l, max(0.0, fuel_tank_capacity - state.fuel_l))
                    state.fuel_l += actual_refuel
                    state.total_refueled_l += actual_refuel
                    if state.limp_reason in {None, "fuel"} and actual_refuel > 0:
                        state.limp_mode = False
                        state.limp_reason = None
                else:
                    warnings.append(f"Lap {lap_index + 1}: refuel specified for level without fuel rules.")

            state.crawl_mode = False
            state.speed_mps = pit_exit_speed
        elif pit_data is None:
            warnings.append(f"Lap {lap_index + 1}: missing pit object, assumed no pit.")

    if state.current_tyre_id not in tyre_id_to_compound and tyre_id_to_compound:
        errors.append("Runtime tyre state invalid.")

    metrics = ValidationMetrics(
        race_time_s=state.race_time_s,
        fuel_used_l=state.fuel_used_l,
        fuel_remaining_l=state.fuel_l,
        tyre_degradation_sum=sum(state.tyre_degradation.values()),
        crashes=state.crashes,
        blowouts=state.blowouts,
        pit_stops=state.pit_stops,
        refueled_l=state.total_refueled_l,
    )

    score = compute_score(
        level_number=level_number,
        time_reference_s=time_reference,
        race_time_s=metrics.race_time_s,
        fuel_used_l=metrics.fuel_used_l,
        fuel_soft_cap_limit_l=fuel_soft_cap,
        tyre_degradation_sum=metrics.tyre_degradation_sum,
        blowouts=metrics.blowouts,
    )

    return ValidationResult(
        valid=len(errors) == 0,
        errors=errors,
        warnings=warnings,
        metrics=metrics,
        score=score,
    )


def validate_submission_file(level_path: str, submission_path: str) -> ValidationResult:
    with open(level_path, "r", encoding="utf-8") as file:
        level_data = json.load(file)
    with open(submission_path, "r", encoding="utf-8") as file:
        submission_data = json.load(file)
    return validate_submission_data(level_data, submission_data)
