from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from typing import Any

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


def _safe_sqrt(value: float) -> float:
    return math.sqrt(value) if value > 0 else 0.0


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


@dataclass
class Segment:
    id: int
    type: str
    length_m: float
    radius_m: float | None = None


@dataclass
class WeatherCondition:
    id: int
    condition: str
    duration_s: float
    acceleration_multiplier: float
    deceleration_multiplier: float


@dataclass
class LevelSpec:
    level_number: int
    raw: dict[str, Any]
    max_speed: float
    accel: float
    brake: float
    limp_speed: float
    crawl_speed: float
    tank_capacity: float
    initial_fuel: float
    fuel_base_rate: float
    laps: int
    base_pit_stop_time: float
    pit_tyre_swap_time: float
    pit_refuel_rate: float
    corner_crash_penalty: float
    pit_exit_speed: float
    fuel_soft_cap: float
    starting_weather_condition_id: int
    segments: list[Segment]
    tyre_properties: dict[str, dict[str, float]]
    available_sets: dict[int, str]
    weather_conditions: list[WeatherCondition]

    @property
    def track_length(self) -> float:
        return sum(segment.length_m for segment in self.segments)

    @property
    def supports_fuel(self) -> bool:
        return self.level_number >= 2

    @property
    def supports_weather(self) -> bool:
        return self.level_number >= 3 and len(self.weather_conditions) > 0

    @property
    def supports_degradation(self) -> bool:
        return self.level_number >= 4

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> "LevelSpec":
        car = raw.get("car", {})
        race = raw.get("race", {})
        track = raw.get("track", {})
        tyres = raw.get("tyres", {}).get("properties", {})
        available_sets_raw = raw.get("available_sets", [])
        weather_raw = raw.get("weather", {}).get("conditions", [])

        race_name = str(race.get("name", ""))
        level_match = re.search(r"Level\s+(\d+)", race_name)
        level_number = int(level_match.group(1)) if level_match else 1

        segments: list[Segment] = []
        for segment in track.get("segments", []):
            segments.append(
                Segment(
                    id=int(segment["id"]),
                    type=str(segment["type"]),
                    length_m=float(segment["length_m"]),
                    radius_m=float(segment["radius_m"]) if "radius_m" in segment else None,
                )
            )

        available_sets: dict[int, str] = {}
        for entry in available_sets_raw:
            compound = str(entry.get("compound"))
            for set_id in entry.get("ids", []):
                available_sets[int(set_id)] = compound

        weather_conditions: list[WeatherCondition] = []
        for condition in weather_raw:
            weather_conditions.append(
                WeatherCondition(
                    id=int(condition.get("id", 0)),
                    condition=str(condition.get("condition", "dry")),
                    duration_s=float(condition.get("duration_s", 0.0)),
                    acceleration_multiplier=float(condition.get("acceleration_multiplier", 1.0)),
                    deceleration_multiplier=float(condition.get("deceleration_multiplier", 1.0)),
                )
            )

        return cls(
            level_number=level_number,
            raw=raw,
            max_speed=_num(car, "max_speed_m/s"),
            accel=_num(car, "accel_m/se2", "accel_m/s2"),
            brake=_num(car, "brake_m/se2", "brake_m/s2"),
            limp_speed=_num(car, "limp_constant_m/s"),
            crawl_speed=_num(car, "crawl_constant_m/s"),
            tank_capacity=_num(car, "fuel_tank_capacity_l"),
            initial_fuel=_num(car, "initial_fuel_l"),
            fuel_base_rate=_num(car, "fuel_consumption_l/m", default=0.0005),
            laps=int(race.get("laps", 0)),
            base_pit_stop_time=_num(race, "base_pit_stop_time_s"),
            pit_tyre_swap_time=_num(race, "pit_tyre_swap_time_s"),
            pit_refuel_rate=_num(race, "pit_refuel_rate_l/s"),
            corner_crash_penalty=_num(race, "corner_crash_penalty_s"),
            pit_exit_speed=_num(race, "pit_exit_speed_m/s"),
            fuel_soft_cap=_num(race, "fuel_soft_cap_limit_l", "fuel_soft_cap_limit", default=9999.0),
            starting_weather_condition_id=int(race.get("starting_weather_condition_id", 1)),
            segments=segments,
            tyre_properties={k: {kk: float(vv) for kk, vv in v.items()} for k, v in tyres.items()},
            available_sets=available_sets,
            weather_conditions=weather_conditions,
        )


@dataclass(frozen=True)
class SolverConfig:
    speed_scale: float = 1.0
    brake_scale: float = 1.0
    level_speed_factors: dict[int, float] = field(default_factory=lambda: {1: 0.96, 2: 0.86, 3: 0.82, 4: 0.58})
    weather_speed_factors: dict[str, float] = field(
        default_factory=lambda: {"dry": 1.00, "cold": 0.97, "light_rain": 0.90, "heavy_rain": 0.82}
    )
    corner_safety_min: float = 1.5
    corner_safety_ratio: float = 0.03
    fuel_risk_laps: float = 1.05
    fuel_topup_laps_l23: int = 8
    fuel_topup_laps_l4: int = 6
    grip_gain_threshold_l3: float = 0.15
    grip_gain_threshold_l4: float = 0.35
    tyre_hard_stop_remaining: float = 0.12
    tyre_soft_stop_remaining: float = 0.20
    weather_transition_buffer_s: float = 6.0
    tyre_forecast_buffer_l4: float = 0.06


class WeatherCycle:
    def __init__(self, spec: LevelSpec) -> None:
        self.conditions = list(spec.weather_conditions)
        if not self.conditions:
            self.conditions = [
                WeatherCondition(
                    id=1,
                    condition="dry",
                    duration_s=1000000.0,
                    acceleration_multiplier=1.0,
                    deceleration_multiplier=1.0,
                )
            ]
        self.total_duration = sum(max(0.0, condition.duration_s) for condition in self.conditions)
        self.id_to_index = {condition.id: index for index, condition in enumerate(self.conditions)}
        self.start_index = self.id_to_index.get(spec.starting_weather_condition_id, 0)

    def at(self, time_s: float) -> WeatherCondition:
        if len(self.conditions) == 1:
            return self.conditions[0]
        if self.total_duration <= 0:
            return self.conditions[self.start_index]

        elapsed = time_s % self.total_duration
        index = self.start_index
        while True:
            condition = self.conditions[index]
            if elapsed < condition.duration_s:
                return condition
            elapsed -= condition.duration_s
            index = (index + 1) % len(self.conditions)


@dataclass
class SimulationState:
    time_s: float = 0.0
    speed_mps: float = 0.0
    fuel_l: float = 0.0
    current_tyre_id: int = 0
    tyre_degradation: dict[int, float] = field(default_factory=dict)
    limp_mode: bool = False
    limp_reason: str | None = None
    crawl_mode: bool = False
    crash_count: int = 0
    blowout_count: int = 0
    total_refueled_l: float = 0.0
    total_fuel_used_l: float = 0.0

    def clone(self) -> "SimulationState":
        return SimulationState(
            time_s=self.time_s,
            speed_mps=self.speed_mps,
            fuel_l=self.fuel_l,
            current_tyre_id=self.current_tyre_id,
            tyre_degradation=dict(self.tyre_degradation),
            limp_mode=self.limp_mode,
            limp_reason=self.limp_reason,
            crawl_mode=self.crawl_mode,
            crash_count=self.crash_count,
            blowout_count=self.blowout_count,
            total_refueled_l=self.total_refueled_l,
            total_fuel_used_l=self.total_fuel_used_l,
        )


class RaceSolver:
    def __init__(self, spec: LevelSpec, config: SolverConfig | None = None) -> None:
        self.spec = spec
        self.config = config or SolverConfig()
        self.weather = WeatherCycle(spec)
        self.tyre_ids_by_compound: dict[str, list[int]] = {}
        for tyre_id, compound in spec.available_sets.items():
            self.tyre_ids_by_compound.setdefault(compound, []).append(tyre_id)
        for ids in self.tyre_ids_by_compound.values():
            ids.sort()

    def generate_submission(self) -> dict[str, Any]:
        initial_tyre_id = self._choose_initial_tyre_id()
        state = SimulationState(
            time_s=0.0,
            speed_mps=0.0,
            fuel_l=self.spec.initial_fuel if self.spec.supports_fuel else self.spec.tank_capacity,
            current_tyre_id=initial_tyre_id,
            tyre_degradation={tyre_id: 0.0 for tyre_id in self.spec.available_sets},
        )

        laps_output: list[dict[str, Any]] = []

        for lap_number in range(1, self.spec.laps + 1):
            lap_entry = {"lap": lap_number, "segments": []}

            for segment_index, segment in enumerate(self.spec.segments):
                if segment.type == "straight":
                    action = self._decide_straight_action(state, segment_index)
                    lap_entry["segments"].append(
                        {
                            "id": segment.id,
                            "type": "straight",
                            "target_m/s": round(action["target_m/s"], 6),
                            "brake_start_m_before_next": round(action["brake_start_m_before_next"], 6),
                        }
                    )
                else:
                    action = {"id": segment.id, "type": "corner"}
                    lap_entry["segments"].append(action)

                self._simulate_segment(state, segment, action)

            pit_action = self._decide_pit(state, lap_number)
            lap_entry["pit"] = pit_action
            self._apply_pit_stop(state, pit_action)

            laps_output.append(lap_entry)

        return {
            "initial_tyre_id": initial_tyre_id,
            "laps": laps_output,
        }

    def _choose_initial_tyre_id(self) -> int:
        weather = self.weather.at(0.0).condition
        preferred = self._best_compound_for_condition(weather, prefer_durability=self.spec.level_number >= 4)
        preferred_ids = self.tyre_ids_by_compound.get(preferred, [])
        if preferred_ids:
            return preferred_ids[0]
        return sorted(self.spec.available_sets.keys())[0]

    def _estimate_lap_fuel_use(self) -> float:
        avg_speed = self.spec.max_speed * (0.76 if self.spec.level_number >= 3 else 0.80)
        return self.spec.track_length * (self.spec.fuel_base_rate + FUEL_DRAG_RATE * avg_speed * avg_speed)

    def _compound_for_current_tyre(self, state: SimulationState) -> str:
        return self.spec.available_sets[state.current_tyre_id]

    def _tyre_degradation_rate(self, compound: str, weather_name: str) -> float:
        prop = self.spec.tyre_properties.get(compound, {})
        key = WEATHER_TO_DEGRADE_KEY.get(weather_name, "dry_degradation")
        return float(prop.get(key, 0.1))

    def _current_tyre_friction(self, state: SimulationState, weather_name: str) -> float:
        compound = self._compound_for_current_tyre(state)
        prop = self.spec.tyre_properties.get(compound, {})
        weather_key = WEATHER_TO_FRICTION_KEY.get(weather_name, "dry_friction_multiplier")
        weather_multiplier = float(prop.get(weather_key, 1.0))
        base = BASE_FRICTION.get(compound, 1.0)
        degrade = state.tyre_degradation.get(state.current_tyre_id, 0.0) if self.spec.supports_degradation else 0.0
        friction = (base - degrade) * weather_multiplier
        return max(0.05, friction)

    def _max_corner_speed(self, state: SimulationState, radius_m: float, weather_name: str) -> float:
        friction = self._current_tyre_friction(state, weather_name)
        return _safe_sqrt(friction * GRAVITY * radius_m) + self.spec.crawl_speed

    def _conservative_corner_speed_limit(
        self,
        state: SimulationState,
        radius_m: float,
        straight_distance_m: float,
        planned_target_mps: float,
    ) -> float:
        """
        Estimate a safe corner limit by sampling weather between now and corner entry.
        This protects against mid-straight weather transitions before the next corner.
        """
        current_weather = self.weather.at(state.time_s).condition if self.spec.supports_weather else "dry"
        limit = self._max_corner_speed(state, radius_m, current_weather)
        if not self.spec.supports_weather:
            return limit

        entry_speed = _clamp(planned_target_mps, self.spec.crawl_speed, self.spec.max_speed)
        avg_speed = max(self.spec.crawl_speed, (max(state.speed_mps, self.spec.crawl_speed) + entry_speed) / 2.0)
        travel_time = straight_distance_m / max(avg_speed, 0.1)
        horizon = max(2.0, travel_time + self.config.weather_transition_buffer_s)
        for offset in (0.0, 0.33 * horizon, 0.66 * horizon, horizon):
            weather_name = self.weather.at(state.time_s + offset).condition
            limit = min(limit, self._max_corner_speed(state, radius_m, weather_name))
        return limit

    def _next_corner_radius(self, segment_index: int) -> float | None:
        if segment_index + 1 >= len(self.spec.segments):
            return None
        next_segment = self.spec.segments[segment_index + 1]
        if next_segment.type != "corner" or next_segment.radius_m is None:
            return None
        return next_segment.radius_m

    def _upcoming_corner_chain_min_radius(self, segment_index: int) -> float | None:
        """
        Return the minimum radius across the immediate upcoming corner chain.
        A corner chain is consecutive corner segments after the current straight.
        """
        if segment_index + 1 >= len(self.spec.segments):
            return None

        idx = segment_index + 1
        if self.spec.segments[idx].type != "corner":
            return None

        min_radius: float | None = None
        while idx < len(self.spec.segments) and self.spec.segments[idx].type == "corner":
            radius = self.spec.segments[idx].radius_m
            if radius is not None:
                if min_radius is None or radius < min_radius:
                    min_radius = radius
            idx += 1
        return min_radius

    def _upcoming_corner_chain_segments(self, segment_index: int) -> list[Segment]:
        idx = segment_index + 1
        if idx >= len(self.spec.segments) or self.spec.segments[idx].type != "corner":
            return []

        corners: list[Segment] = []
        while idx < len(self.spec.segments) and self.spec.segments[idx].type == "corner":
            corners.append(self.spec.segments[idx])
            idx += 1
        return corners

    def _profile_for_exit_speed(
        self,
        state: SimulationState,
        segment: Segment,
        exit_speed_mps: float,
        accel_mult: float,
        brake_mult: float,
    ) -> dict[str, float]:
        initial_speed = max(state.speed_mps, self.spec.crawl_speed if state.crawl_mode else 0.0)
        target_cap = _clamp(self.spec.max_speed * max(0.35, self.config.speed_scale), self.spec.crawl_speed, self.spec.max_speed)
        exit_speed_mps = _clamp(exit_speed_mps, self.spec.crawl_speed, target_cap)
        effective_accel = max(0.1, self.spec.accel * accel_mult)
        effective_brake = max(0.1, self.spec.brake * brake_mult * self.config.brake_scale)

        numerator = (
            2.0 * effective_accel * effective_brake * segment.length_m
            + effective_brake * initial_speed * initial_speed
            + effective_accel * exit_speed_mps * exit_speed_mps
        )
        denominator = effective_accel + effective_brake
        peak_speed = _safe_sqrt(numerator / max(denominator, 0.1))
        target_speed = min(peak_speed, target_cap)
        brake_distance = 0.0

        if target_speed > exit_speed_mps:
            brake_distance = max(0.0, (target_speed * target_speed - exit_speed_mps * exit_speed_mps) / (2.0 * effective_brake))
        brake_distance = _clamp(brake_distance, 0.0, segment.length_m)

        return {
            "target_m/s": _clamp(target_speed, self.spec.crawl_speed, target_cap),
            "brake_start_m_before_next": brake_distance,
        }

    def _simulate_candidate_through_corner_chain(
        self,
        state: SimulationState,
        segment_index: int,
        action: dict[str, float],
    ) -> SimulationState | None:
        candidate = state.clone()
        segment = self.spec.segments[segment_index]
        weather = self.weather.at(candidate.time_s) if self.spec.supports_weather else WeatherCondition(
            id=1,
            condition="dry",
            duration_s=1000000.0,
            acceleration_multiplier=1.0,
            deceleration_multiplier=1.0,
        )
        start_blowouts = candidate.blowout_count
        self._simulate_straight(candidate, segment, action, weather)
        if candidate.limp_mode or candidate.blowout_count > start_blowouts:
            return None

        for corner in self._upcoming_corner_chain_segments(segment_index):
            weather = self.weather.at(candidate.time_s) if self.spec.supports_weather else WeatherCondition(
                id=1,
                condition="dry",
                duration_s=1000000.0,
                acceleration_multiplier=1.0,
                deceleration_multiplier=1.0,
            )
            before_crashes = candidate.crash_count
            before_blowouts = candidate.blowout_count
            self._simulate_corner(candidate, corner, weather)
            if (
                candidate.crash_count > before_crashes
                or candidate.blowout_count > before_blowouts
                or candidate.limp_mode
            ):
                return None
        return candidate

    def _fastest_safe_straight_action(self, state: SimulationState, segment_index: int) -> dict[str, float]:
        segment = self.spec.segments[segment_index]
        weather = self.weather.at(state.time_s) if self.spec.supports_weather else WeatherCondition(
            id=1,
            condition="dry",
            duration_s=1000000.0,
            acceleration_multiplier=1.0,
            deceleration_multiplier=1.0,
        )
        accel_mult = weather.acceleration_multiplier
        brake_mult = weather.deceleration_multiplier
        target_cap = _clamp(self.spec.max_speed * max(0.35, self.config.speed_scale), self.spec.crawl_speed, self.spec.max_speed)

        corners = self._upcoming_corner_chain_segments(segment_index)
        if not corners or state.limp_mode:
            return {
                "target_m/s": target_cap,
                "brake_start_m_before_next": 0.0,
            }

        low = self.spec.crawl_speed
        high = target_cap
        samples = 24
        best_action: dict[str, float] | None = None
        best_exit_speed = low
        upper_unsafe = high

        for sample_idx in range(samples, -1, -1):
            ratio = sample_idx / samples
            candidate_exit_speed = low + (high - low) * ratio
            candidate_action = self._profile_for_exit_speed(
                state=state,
                segment=segment,
                exit_speed_mps=candidate_exit_speed,
                accel_mult=accel_mult,
                brake_mult=brake_mult,
            )
            if self._simulate_candidate_through_corner_chain(state, segment_index, candidate_action) is not None:
                best_action = candidate_action
                best_exit_speed = candidate_exit_speed
                break
            upper_unsafe = candidate_exit_speed

        if best_action is None:
            return self._profile_for_exit_speed(
                state=state,
                segment=segment,
                exit_speed_mps=self.spec.crawl_speed,
                accel_mult=accel_mult,
                brake_mult=brake_mult,
            )

        refine_low = _clamp(best_exit_speed, self.spec.crawl_speed, target_cap)
        refine_high = upper_unsafe
        best_refined = best_action

        for _ in range(16):
            if refine_high - refine_low < 0.0005:
                break
            candidate_exit_speed = (refine_low + refine_high) / 2.0
            candidate_action = self._profile_for_exit_speed(
                state=state,
                segment=segment,
                exit_speed_mps=candidate_exit_speed,
                accel_mult=accel_mult,
                brake_mult=brake_mult,
            )
            if self._simulate_candidate_through_corner_chain(state, segment_index, candidate_action) is not None:
                best_refined = candidate_action
                best_exit_speed = candidate_exit_speed
                refine_low = candidate_exit_speed
            else:
                refine_high = candidate_exit_speed

        return best_refined

    def _speed_mode_factor(self, weather_name: str, state: SimulationState) -> float:
        factor = self.config.level_speed_factors.get(self.spec.level_number, 0.80)
        weather_factor = self.config.weather_speed_factors.get(weather_name, 1.0)
        factor *= weather_factor
        factor *= self.config.speed_scale

        if self.spec.supports_fuel and self.spec.tank_capacity > 0:
            fuel_ratio = state.fuel_l / self.spec.tank_capacity
            if fuel_ratio < 0.20:
                factor *= 0.90
            elif fuel_ratio < 0.30:
                factor *= 0.95

        if self.spec.supports_degradation:
            compound = self._compound_for_current_tyre(state)
            lifespan = self.spec.tyre_properties.get(compound, {}).get("life_span", 1.0)
            used = state.tyre_degradation.get(state.current_tyre_id, 0.0)
            remaining = lifespan - used
            if remaining < 0.20:
                factor *= 0.88
            elif remaining < 0.35:
                factor *= 0.93

        return _clamp(factor, 0.35, 0.99)

    def _decide_straight_action(self, state: SimulationState, segment_index: int) -> dict[str, float]:
        return self._fastest_safe_straight_action(state, segment_index)

    def _forecast_laps_without_pitting(self, state: SimulationState, laps_to_run: int) -> SimulationState:
        forecast = state.clone()
        forecast.fuel_l = max(forecast.fuel_l, 1_000_000.0)

        for _ in range(laps_to_run):
            for segment_index, segment in enumerate(self.spec.segments):
                if segment.type == "straight":
                    action = self._decide_straight_action(forecast, segment_index)
                else:
                    action = {"id": segment.id, "type": "corner"}
                self._simulate_segment(forecast, segment, action)
        return forecast

    def _can_finish_next_lap_without_pit(self, state: SimulationState) -> bool:
        forecast = state.clone()
        start_crashes = forecast.crash_count
        start_blowouts = forecast.blowout_count

        for segment_index, segment in enumerate(self.spec.segments):
            if segment.type == "straight":
                action = self._decide_straight_action(forecast, segment_index)
            else:
                action = {"id": segment.id, "type": "corner"}
            self._simulate_segment(forecast, segment, action)
            if forecast.crash_count > start_crashes or forecast.blowout_count > start_blowouts or forecast.limp_mode:
                return False
        return True

    def _fuel_use(self, initial_speed: float, final_speed: float, distance_m: float) -> float:
        if not self.spec.supports_fuel:
            return 0.0
        avg_speed = (initial_speed + final_speed) / 2.0
        return (self.spec.fuel_base_rate + FUEL_DRAG_RATE * avg_speed * avg_speed) * distance_m

    def _consume_fuel(self, state: SimulationState, amount_l: float) -> None:
        if amount_l <= 0:
            return
        state.total_fuel_used_l += amount_l
        state.fuel_l -= amount_l
        if state.fuel_l <= 0:
            state.fuel_l = 0.0
            state.limp_mode = True
            state.limp_reason = "fuel"

    def _apply_degradation_straight(
        self,
        state: SimulationState,
        weather_name: str,
        distance_m: float,
        speed_before_brake: float,
        speed_after_brake: float,
    ) -> None:
        if not self.spec.supports_degradation:
            return
        compound = self._compound_for_current_tyre(state)
        rate = self._tyre_degradation_rate(compound, weather_name)
        straight_deg = rate * distance_m * K_STRAIGHT
        braking_deg = max(
            0.0,
            ((speed_before_brake / 100.0) ** 2 - (speed_after_brake / 100.0) ** 2) * K_BRAKING * rate,
        )
        state.tyre_degradation[state.current_tyre_id] = state.tyre_degradation.get(state.current_tyre_id, 0.0) + straight_deg + braking_deg

    def _apply_degradation_corner(self, state: SimulationState, weather_name: str, speed_mps: float, radius_m: float) -> None:
        if not self.spec.supports_degradation:
            return
        compound = self._compound_for_current_tyre(state)
        rate = self._tyre_degradation_rate(compound, weather_name)
        corner_deg = K_CORNER * (speed_mps * speed_mps) / max(radius_m, 1.0) * rate
        state.tyre_degradation[state.current_tyre_id] = state.tyre_degradation.get(state.current_tyre_id, 0.0) + corner_deg

    def _check_blowout(self, state: SimulationState) -> None:
        if not self.spec.supports_degradation:
            return
        compound = self._compound_for_current_tyre(state)
        lifespan = float(self.spec.tyre_properties.get(compound, {}).get("life_span", 1.0))
        used = state.tyre_degradation.get(state.current_tyre_id, 0.0)
        if used >= lifespan and not state.limp_mode:
            state.blowout_count += 1
            state.limp_mode = True
            state.limp_reason = "tyre"

    def _simulate_segment(self, state: SimulationState, segment: Segment, action: dict[str, Any]) -> None:
        weather = self.weather.at(state.time_s) if self.spec.supports_weather else WeatherCondition(
            id=1,
            condition="dry",
            duration_s=1000000.0,
            acceleration_multiplier=1.0,
            deceleration_multiplier=1.0,
        )

        if segment.type == "straight":
            self._simulate_straight(state, segment, action, weather)
        else:
            self._simulate_corner(state, segment, weather)

        self._check_blowout(state)

    def _simulate_straight(self, state: SimulationState, segment: Segment, action: dict[str, Any], weather: WeatherCondition) -> None:
        distance = segment.length_m
        initial_speed = max(state.speed_mps, self.spec.crawl_speed if state.crawl_mode else 0.0)
        target_speed = _clamp(float(action.get("target_m/s", self.spec.max_speed)), self.spec.crawl_speed, self.spec.max_speed)
        brake_distance = _clamp(float(action.get("brake_start_m_before_next", 0.0)), 0.0, distance)
        pre_brake_distance = max(0.0, distance - brake_distance)
        effective_accel = max(0.1, self.spec.accel * weather.acceleration_multiplier)
        effective_brake = max(0.1, self.spec.brake * weather.deceleration_multiplier)

        state.crawl_mode = False

        if state.limp_mode:
            speed = max(self.spec.limp_speed, self.spec.crawl_speed)
            state.time_s += distance / max(speed, 0.1)
            self._consume_fuel(state, self._fuel_use(initial_speed, speed, distance))
            state.speed_mps = speed
            return

        speed_before_brake = initial_speed
        time_spent = 0.0

        if target_speed > initial_speed and pre_brake_distance > 0:
            distance_to_target = max(0.0, (target_speed * target_speed - initial_speed * initial_speed) / (2.0 * effective_accel))
            if distance_to_target >= pre_brake_distance:
                speed_before_brake = _safe_sqrt(initial_speed * initial_speed + 2.0 * effective_accel * pre_brake_distance)
                accel_time = (speed_before_brake - initial_speed) / effective_accel
                time_spent += accel_time
            else:
                speed_before_brake = target_speed
                accel_time = (target_speed - initial_speed) / effective_accel
                cruise_distance = pre_brake_distance - distance_to_target
                time_spent += accel_time + cruise_distance / max(target_speed, 0.1)
        else:
            speed_before_brake = initial_speed
            if pre_brake_distance > 0:
                time_spent += pre_brake_distance / max(speed_before_brake, 0.1)

        if brake_distance > 0:
            final_sq = max(0.0, speed_before_brake * speed_before_brake - 2.0 * effective_brake * brake_distance)
            speed_after_brake = max(self.spec.crawl_speed, _safe_sqrt(final_sq))
            if speed_before_brake > speed_after_brake:
                time_spent += (speed_before_brake - speed_after_brake) / effective_brake
            else:
                time_spent += brake_distance / max(speed_after_brake, 0.1)
        else:
            speed_after_brake = speed_before_brake

        state.time_s += time_spent
        self._consume_fuel(state, self._fuel_use(initial_speed, speed_after_brake, distance))
        self._apply_degradation_straight(
            state=state,
            weather_name=weather.condition,
            distance_m=distance,
            speed_before_brake=speed_before_brake,
            speed_after_brake=speed_after_brake,
        )
        state.speed_mps = speed_after_brake

    def _simulate_corner(self, state: SimulationState, segment: Segment, weather: WeatherCondition) -> None:
        distance = segment.length_m
        radius = segment.radius_m if segment.radius_m is not None else 1.0

        if state.limp_mode:
            speed = max(self.spec.limp_speed, self.spec.crawl_speed)
            state.time_s += distance / max(speed, 0.1)
            self._consume_fuel(state, self._fuel_use(speed, speed, distance))
            state.speed_mps = speed
            return

        entry_speed = max(state.speed_mps, self.spec.crawl_speed)
        if state.crawl_mode:
            corner_speed = self.spec.crawl_speed
            crashed = False
        else:
            limit = self._max_corner_speed(state, radius, weather.condition)
            crashed = entry_speed > limit
            corner_speed = self.spec.crawl_speed if crashed else entry_speed

        if crashed:
            state.crash_count += 1
            state.time_s += self.spec.corner_crash_penalty
            state.crawl_mode = True
            if self.spec.supports_degradation:
                state.tyre_degradation[state.current_tyre_id] = state.tyre_degradation.get(state.current_tyre_id, 0.0) + 0.1

        state.time_s += distance / max(corner_speed, 0.1)
        self._consume_fuel(state, self._fuel_use(corner_speed, corner_speed, distance))
        self._apply_degradation_corner(state, weather.condition, corner_speed, radius)
        state.speed_mps = corner_speed

    def _best_compound_for_condition(self, condition: str, prefer_durability: bool) -> str:
        best_compound = "Medium"
        best_score = -1e9
        for compound, props in self.spec.tyre_properties.items():
            base = BASE_FRICTION.get(compound, 1.0)
            weather_key = WEATHER_TO_FRICTION_KEY.get(condition, "dry_friction_multiplier")
            degrade_key = WEATHER_TO_DEGRADE_KEY.get(condition, "dry_degradation")
            grip_score = base * float(props.get(weather_key, 1.0))
            degrade_penalty = float(props.get(degrade_key, 0.1))
            score = grip_score
            if prefer_durability:
                score -= degrade_penalty * 1.35
            if score > best_score:
                best_score = score
                best_compound = compound
        return best_compound

    def _pick_tyre_set(
        self,
        desired_compound: str,
        state: SimulationState,
        *,
        exclude_tyre_id: int | None = None,
    ) -> int | None:
        candidates = self.tyre_ids_by_compound.get(desired_compound, [])
        if not candidates:
            return None

        compound_props = self.spec.tyre_properties.get(desired_compound, {})
        lifespan = float(compound_props.get("life_span", 1.0))

        best_id = None
        best_remaining = -1.0
        for tyre_id in candidates:
            if exclude_tyre_id is not None and tyre_id == exclude_tyre_id:
                continue
            used = state.tyre_degradation.get(tyre_id, 0.0)
            remaining = lifespan - used
            if remaining > best_remaining:
                best_remaining = remaining
                best_id = tyre_id
        if best_id is None or best_remaining <= 0.02:
            return None
        return best_id

    def _pick_any_viable_set(self, state: SimulationState, *, exclude_tyre_id: int | None = None) -> int | None:
        best_id: int | None = None
        best_remaining = -1.0
        for tyre_id, compound in self.spec.available_sets.items():
            if exclude_tyre_id is not None and tyre_id == exclude_tyre_id:
                continue
            lifespan = float(self.spec.tyre_properties.get(compound, {}).get("life_span", 1.0))
            used = state.tyre_degradation.get(tyre_id, 0.0)
            remaining = lifespan - used
            if remaining > best_remaining:
                best_remaining = remaining
                best_id = tyre_id
        if best_id is None or best_remaining <= 0.02:
            return None
        return best_id

    def _forecast_next_lap_on_tyre(
        self,
        state: SimulationState,
        tyre_id: int,
    ) -> tuple[float, float, float] | None:
        forecast = state.clone()
        forecast.current_tyre_id = tyre_id
        forecast.speed_mps = self.spec.pit_exit_speed
        forecast.limp_mode = False
        forecast.limp_reason = None
        forecast.crawl_mode = False
        forecast.fuel_l = max(forecast.fuel_l, 1_000_000.0)

        before_time = forecast.time_s
        before_crashes = forecast.crash_count
        before_blowouts = forecast.blowout_count
        before_deg = forecast.tyre_degradation.get(tyre_id, 0.0)

        for segment_index, segment in enumerate(self.spec.segments):
            if segment.type == "straight":
                action = self._decide_straight_action(forecast, segment_index)
            else:
                action = {"id": segment.id, "type": "corner"}
            self._simulate_segment(forecast, segment, action)

        if forecast.crash_count > before_crashes or forecast.blowout_count > before_blowouts or forecast.limp_mode:
            return None

        compound = self.spec.available_sets[tyre_id]
        lifespan = float(self.spec.tyre_properties.get(compound, {}).get("life_span", 1.0))
        used = forecast.tyre_degradation.get(tyre_id, 0.0)
        remaining = lifespan - used
        degradation_gain = used - before_deg
        lap_time_s = forecast.time_s - before_time
        return lap_time_s, degradation_gain, remaining

    def _choose_level4_replacement_set(
        self,
        state: SimulationState,
        desired_compound: str,
        current_compound: str,
    ) -> int | None:
        candidates: list[int] = []
        for compound_name in (desired_compound, current_compound):
            for tyre_id in self.tyre_ids_by_compound.get(compound_name, []):
                if tyre_id != state.current_tyre_id and tyre_id not in candidates:
                    candidates.append(tyre_id)

        for tyre_id in sorted(self.spec.available_sets.keys()):
            if tyre_id != state.current_tyre_id and tyre_id not in candidates:
                candidates.append(tyre_id)

        best_id: int | None = None
        best_key: tuple[float, float, float, float] | None = None

        for tyre_id in candidates:
            compound = self.spec.available_sets[tyre_id]
            lifespan = float(self.spec.tyre_properties.get(compound, {}).get("life_span", 1.0))
            used = state.tyre_degradation.get(tyre_id, 0.0)
            remaining_now = lifespan - used
            if remaining_now <= 0.02:
                continue

            forecast = self._forecast_next_lap_on_tyre(state, tyre_id)
            if forecast is None:
                continue
            lap_time_s, degradation_gain, remaining_after = forecast
            if remaining_after <= 0.03:
                continue
            preference = 1.0 if compound == desired_compound else 0.0
            key = (-lap_time_s, preference, degradation_gain, remaining_after)
            if best_key is None or key > best_key:
                best_key = key
                best_id = tyre_id

        if best_id is not None:
            return best_id

        return self._pick_any_viable_set(state, exclude_tyre_id=state.current_tyre_id)

    def _choose_replacement_set(
        self,
        state: SimulationState,
        desired_compound: str,
        current_compound: str,
    ) -> int | None:
        if self.spec.level_number >= 4:
            return self._choose_level4_replacement_set(state, desired_compound, current_compound)

        replacement = self._pick_tyre_set(desired_compound, state, exclude_tyre_id=state.current_tyre_id)
        if replacement is not None:
            return replacement

        replacement = self._pick_tyre_set(current_compound, state, exclude_tyre_id=state.current_tyre_id)
        if replacement is not None:
            return replacement

        return self._pick_any_viable_set(state, exclude_tyre_id=state.current_tyre_id)

    def _decide_pit(self, state: SimulationState, lap_number: int) -> dict[str, Any]:
        if lap_number >= self.spec.laps:
            return {"enter": False}

        need_pit = False
        tyre_change_set_id: int | None = None
        refuel_amount = 0.0
        laps_left = self.spec.laps - lap_number

        if self.spec.supports_fuel:
            fuel_risk = not self._can_finish_next_lap_without_pit(state)
            if fuel_risk:
                need_pit = True

            if fuel_risk:
                if self.spec.level_number <= 3:
                    finish_forecast = self._forecast_laps_without_pitting(state, laps_left)
                    remaining_need = max(0.0, finish_forecast.total_fuel_used_l - state.total_fuel_used_l)
                    target_fuel = min(self.spec.tank_capacity, remaining_need)
                else:
                    target_laps = min(laps_left, self.config.fuel_topup_laps_l4)
                    forecast = self._forecast_laps_without_pitting(state, max(1, target_laps))
                    remaining_need = max(0.0, forecast.total_fuel_used_l - state.total_fuel_used_l)
                    target_fuel = min(self.spec.tank_capacity, remaining_need)
                refuel_amount = _clamp(target_fuel - state.fuel_l, 0.0, max(0.0, self.spec.tank_capacity - state.fuel_l))

        if self.spec.level_number >= 3:
            next_weather = self.weather.at(state.time_s + self.spec.base_pit_stop_time).condition
            prefer_durability = self.spec.level_number >= 4
            desired_compound = self._best_compound_for_condition(next_weather, prefer_durability)
            current_compound = self._compound_for_current_tyre(state)
            preferred_set = self._pick_tyre_set(desired_compound, state, exclude_tyre_id=state.current_tyre_id)

            current_grip = BASE_FRICTION.get(current_compound, 1.0) * float(
                self.spec.tyre_properties.get(current_compound, {}).get(
                    WEATHER_TO_FRICTION_KEY.get(next_weather, "dry_friction_multiplier"),
                    1.0,
                )
            )
            desired_grip = BASE_FRICTION.get(desired_compound, 1.0) * float(
                self.spec.tyre_properties.get(desired_compound, {}).get(
                    WEATHER_TO_FRICTION_KEY.get(next_weather, "dry_friction_multiplier"),
                    1.0,
                )
            )
            grip_gain = desired_grip - current_grip

            if self.spec.level_number == 3:
                should_change_for_weather = desired_compound != current_compound and grip_gain > self.config.grip_gain_threshold_l3
            else:
                severe_wet_mismatch = (
                    next_weather in {"light_rain", "heavy_rain"}
                    and current_compound in {"Soft", "Medium", "Hard"}
                    and desired_compound in {"Intermediate", "Wet"}
                )
                should_change_for_weather = desired_compound != current_compound and (
                    grip_gain > self.config.grip_gain_threshold_l4 or severe_wet_mismatch
                )
            if should_change_for_weather and preferred_set is not None:
                need_pit = True
                tyre_change_set_id = preferred_set

            if self.spec.supports_degradation:
                current_used = state.tyre_degradation.get(state.current_tyre_id, 0.0)
                current_life = float(self.spec.tyre_properties.get(current_compound, {}).get("life_span", 1.0))
                remaining = current_life - current_used
                hard_stop = self.config.tyre_hard_stop_remaining
                soft_stop = self.config.tyre_soft_stop_remaining
                if self.spec.level_number >= 4:
                    hard_stop += self.config.tyre_forecast_buffer_l4
                    soft_stop += self.config.tyre_forecast_buffer_l4 * 0.5
                soft_stop = max(soft_stop, hard_stop + 0.02)
                replacement = self._choose_replacement_set(state, desired_compound, current_compound)

                if not self._can_finish_next_lap_without_pit(state):
                    if replacement is not None and replacement != state.current_tyre_id:
                        need_pit = True
                        tyre_change_set_id = replacement
                elif state.limp_mode or remaining < hard_stop:
                    if replacement is not None and replacement != state.current_tyre_id:
                        need_pit = True
                        tyre_change_set_id = replacement
                elif remaining < soft_stop and tyre_change_set_id is None:
                    if replacement is not None and replacement != state.current_tyre_id:
                        need_pit = True
                        tyre_change_set_id = replacement

        if not need_pit:
            return {"enter": False}

        pit: dict[str, Any] = {"enter": True}
        if tyre_change_set_id is not None and tyre_change_set_id != state.current_tyre_id:
            pit["tyre_change_set_id"] = int(tyre_change_set_id)
        if self.spec.supports_fuel:
            if refuel_amount <= 0.0:
                emergency_refuel = _clamp(self._estimate_lap_fuel_use() * 1.1, 0.0, max(0.0, self.spec.tank_capacity - state.fuel_l))
                refuel_amount = emergency_refuel
            if refuel_amount > 0:
                pit["fuel_refuel_amount_l"] = round(refuel_amount, 3)
        return pit

    def _apply_pit_stop(self, state: SimulationState, pit_action: dict[str, Any]) -> None:
        if not pit_action.get("enter", False):
            return

        tyre_change_set_id = pit_action.get("tyre_change_set_id")
        refuel_amount = float(pit_action.get("fuel_refuel_amount_l", 0.0))
        changed_tyre = tyre_change_set_id is not None and int(tyre_change_set_id) != state.current_tyre_id

        stop_time = self.spec.base_pit_stop_time
        if changed_tyre:
            stop_time += self.spec.pit_tyre_swap_time
        if refuel_amount > 0 and self.spec.pit_refuel_rate > 0:
            stop_time += refuel_amount / self.spec.pit_refuel_rate

        state.time_s += stop_time

        if changed_tyre:
            state.current_tyre_id = int(tyre_change_set_id)
            if state.limp_reason in {None, "tyre"}:
                state.limp_mode = False
                state.limp_reason = None
        if refuel_amount > 0:
            actual_refuel = min(refuel_amount, max(0.0, self.spec.tank_capacity - state.fuel_l))
            state.fuel_l += actual_refuel
            state.total_refueled_l += actual_refuel
            if actual_refuel > 0 and state.limp_reason in {None, "fuel"}:
                state.limp_mode = False
                state.limp_reason = None

        state.crawl_mode = False
        state.speed_mps = self.spec.pit_exit_speed


def build_submission(input_json_path: str, config: SolverConfig | None = None) -> dict[str, Any]:
    with open(input_json_path, "r", encoding="utf-8") as file:
        raw = json.load(file)
    spec = LevelSpec.from_json(raw)
    solver = RaceSolver(spec, config=config)
    return solver.generate_submission()
