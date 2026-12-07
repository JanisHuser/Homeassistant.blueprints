"""The per-room brain: samples, learns, plans and drives the valves."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, time, timedelta
import logging
import math
import re
from typing import Any

from astral import Observer
from astral.sun import elevation as solar_elevation
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, State, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    CONDITION_CLOUD,
    CONF_AWAY_DELAY,
    CONF_AWAY_TEMP,
    CONF_CLOSED_SETPOINT,
    CONF_COMFORT_TEMP,
    CONF_CYCLE,
    CONF_ECO_TEMP,
    CONF_FLOOR_SENSORS,
    CONF_OPEN_SETPOINT,
    CONF_OUTDOOR_SENSOR,
    CONF_PRESENCE,
    CONF_ROOM_SENSORS,
    CONF_SAVINGS,
    CONF_SCHEDULE,
    CONF_VALVES,
    CONF_WEATHER,
    CONF_WINDOW_DELAY,
    CONF_WINDOWS,
    DEFAULT_AWAY_DELAY_MIN,
    DEFAULT_AWAY_TEMP,
    DEFAULT_COMFORT_TEMP,
    DEFAULT_CYCLE_MIN,
    DEFAULT_ECO_TEMP,
    DEFAULT_SAVINGS,
    DEFAULT_WINDOW_DELAY_MIN,
    DOMAIN,
    FALLBACK_DUTY,
    FLOOR_MIN_OFF,
    FLOOR_OFFSET_MAX_K,
    FORECAST_MAX_AGE_MIN,
    HOME_STATES,
    HORIZON_H,
    LEARN_PAUSE_AFTER_WINDOW_MIN,
    MIN_STEP_COVERAGE,
    MIN_SWITCH_MIN,
    PRESET_AWAY,
    PRESET_COMFORT,
    PRESET_ECO,
    PRESET_SCHEDULE,
    CALENDAR_OFF,
    OFFICE_DEFAULT,
    COMBINE_BOTH,
    COMBINE_EITHER,
    PRESENCE_OFF,
    PRESENCE_ON,
    RETENTION_DROP_K,
    RETENTION_HORIZON_H,
    SAVE_DELAY_S,
    SAVINGS_WEIGHTS,
    STORAGE_VERSION,
    SUN_CLOUD_DAMPING,
    TARGET_AWAY,
    TARGET_LONG_AWAY,
    DEFAULT_LONG_AWAY_H,
    DEFAULT_LONG_AWAY_TEMP,
    EVENT_TIMES_DEFAULT,
    MEANS_DEFAULT,
    MEANS_HOME,
    TARGET_COMFORT,
    TARGET_ECO,
)
from .model import ISSUE_NO_HEAT_LOSS, ISSUE_NO_HEATING_EFFECT, STEP_H, Plan, RoomModel, StepInput
from .shared import get_shared, office_days

_LOGGER = logging.getLogger(__name__)

STEP_MIN = int(STEP_H * 60)
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
RECOMMAND_AFTER = timedelta(minutes=15)
FALLBACK_NO_ROOM_TEMP = "no room temperature"
FALLBACK_PLANNING_FAILED = "planning failed"
STRENGTH = [TARGET_LONG_AWAY, TARGET_AWAY, TARGET_ECO, TARGET_COMFORT]  # strongest first
UNUSABLE = {STATE_UNAVAILABLE, STATE_UNKNOWN, None, ""}


@dataclass
class _Bucket:
    """Minute samples of the running step."""

    room_sum: float = 0.0
    room_n: int = 0
    out_sum: float = 0.0
    out_n: int = 0
    sun_sum: float = 0.0
    ticks: int = 0
    open_ticks: int = 0
    learn_ok: bool = True
    # Started mid-step (after a restart or reload): too short to learn from,
    # but not a sensor problem either.
    partial: bool = False


class RoomController:
    """One room: a config entry."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.conf: dict[str, Any] = {**entry.data, **entry.options}
        self._store: Store = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}")
        self.model = RoomModel()
        self.preset = PRESET_SCHEDULE
        self.hvac_on = True
        # Time control, editable from the dashboard (select / text entities).
        self.rules: dict[str, Any] = {
            "schedule": self.conf.get(CONF_SCHEDULE),
            "presence": PRESENCE_ON if self.conf.get(CONF_PRESENCE) else PRESENCE_OFF,
            "combine": COMBINE_EITHER,
            "follow_calendars": True,  # the rules themselves are shared, see shared.py
            "office": dict(OFFICE_DEFAULT),
            "long_away_h": DEFAULT_LONG_AWAY_H,
            "own_temps": False,  # False: use the shared default temperatures
            "own_office": False,  # False: use the shared out-of-office times
            "floor_min": FLOOR_MIN_OFF,  # the floor never cools below this; 0 = off
        }
        self.targets = {
            TARGET_COMFORT: float(self.conf.get(CONF_COMFORT_TEMP, DEFAULT_COMFORT_TEMP)),
            TARGET_ECO: float(self.conf.get(CONF_ECO_TEMP, DEFAULT_ECO_TEMP)),
            TARGET_AWAY: float(self.conf.get(CONF_AWAY_TEMP, DEFAULT_AWAY_TEMP)),
            TARGET_LONG_AWAY: DEFAULT_LONG_AWAY_TEMP,
        }

        self.skip_reload = False
        self._apply_options()

        # Live readings
        self.room_temp: float | None = None
        self.floor_measured: float | None = None  # from the optional floor sensors
        self.outdoor_temp: float | None = None
        self.sun_now: float = 0.0
        self.window_open = False
        self.window_holds_valve = False
        self.away = False

        # Plan and its products
        self.plan: Plan | None = None
        self.plan_targets: list[float] = []
        self.plan_start: datetime | None = None
        self.duty = 0.0
        self.open_minutes = 0
        self.retention_h: float | None = None
        self.next_heating: datetime | None = None
        # Why the valves run at FALLBACK_DUTY instead of a plan, or None.
        self.fallback_reason: str | None = None
        self.learning_status = "starting"

        self.valve_open: bool | None = None
        self._last_command: datetime | None = None
        self._bucket = _Bucket(partial=True)
        self._window_since: datetime | None = None
        self._window_closed_at: datetime | None = None
        self._away_since: datetime | None = None
        self._forecast: list[tuple[datetime, float | None, float | None]] = []
        self._forecast_at: datetime | None = None
        self._schedule: dict | None = None
        # Matching calendar events in the horizon: (start, end, target, summary)
        # (start, end, target, summary, length of the whole event)
        self._events: list[tuple[datetime, datetime, str, str, timedelta]] = []
        self._listeners: list[Callable[[], None]] = []
        self._unsubs: list[Callable[[], None]] = []
        self._replanning = False
        self._observer = Observer(
            latitude=hass.config.latitude,
            longitude=hass.config.longitude,
            elevation=hass.config.elevation or 0,
        )

    # ---- lifecycle -------------------------------------------------------

    async def async_start(self) -> None:
        stored = await self._store.async_load() or {}
        self.model = RoomModel.from_dict(stored.get("model"))
        self.preset = stored.get("preset", PRESET_SCHEDULE)
        self.hvac_on = stored.get("hvac_on", True)
        self.targets.update(stored.get("targets", {}))
        # Rooms set up before shared defaults existed keep their own values.
        self.rules["own_temps"] = "targets" in stored
        if "rules" in stored:
            self.rules.update(stored["rules"])  # includes a saved own_temps
            self.rules.pop("calendars", None)  # moved to the shared entry
            self.rules["office"] = {**OFFICE_DEFAULT, **self.rules.get("office", {})}

        self._check_model()
        now = dt_util.now()
        self._sample(now)
        await self._replan(now)
        await self._apply_valve(now)
        self._unsubs.append(async_track_time_change(self.hass, self._tick, second=0))

    async def async_stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        await self._store.async_save(self._data_to_save())

    def _data_to_save(self) -> dict:
        return {
            "model": self.model.to_dict(),
            "preset": self.preset,
            "hvac_on": self.hvac_on,
            "targets": self.targets,
            "rules": self.rules,
        }

    def _save(self) -> None:
        self._store.async_delay_save(self._data_to_save, SAVE_DELAY_S)

    @callback
    def add_listener(self, update: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(update)
        return lambda: self._listeners.remove(update)

    @callback
    def _notify(self) -> None:
        for update in list(self._listeners):
            update()

    # ---- user actions ----------------------------------------------------

    @property
    def active_target(self) -> str:
        return self._target_kind(dt_util.now())

    @property
    def target_temp(self) -> float:
        return self.effective_targets[self.active_target]

    @property
    def effective_targets(self) -> dict[str, float]:
        """The room's own temperatures, or the shared defaults."""
        shared = get_shared(self.hass)
        if self.rules["own_temps"] or shared is None:
            return self.targets
        return shared.targets

    @property
    def office_rule(self) -> dict[str, Any]:
        """The room's own out-of-office times, or the house's."""
        shared = get_shared(self.hass)
        if self.rules["own_office"] or shared is None:
            return self.rules["office"]
        return shared.rules["office"]

    def _long_away_hours(self) -> float:
        shared = get_shared(self.hass)
        if self.rules["own_temps"] or shared is None:
            return float(self.rules["long_away_h"])
        return float(shared.rules["long_away_h"])

    @property
    def floor_min(self) -> float | None:
        """The floor temperature the room must not cool below, or None when off."""
        value = float(self.rules.get("floor_min", FLOOR_MIN_OFF))
        return value if value > FLOOR_MIN_OFF else None

    @property
    def floor_temp(self) -> float | None:
        """Floor temperature now: the floor sensor, else the model's estimate."""
        if self.floor_measured is not None:
            return self.floor_measured
        if self.room_temp is None:
            return None
        return self.model.floor_temp(self.room_temp)

    def _floor_offset(self, model: RoomModel, room: float) -> float:
        """Measured minus estimated floor now; 0 without a floor sensor."""
        if self.floor_measured is None:
            return 0.0
        offset = self.floor_measured - model.floor_temp(room)
        return min(max(offset, -FLOOR_OFFSET_MAX_K), FLOOR_OFFSET_MAX_K)

    async def async_set_target(self, kind: str, value: float) -> None:
        self.targets[kind] = value
        await self._changed()

    async def async_set_preset(self, preset: str) -> None:
        self.preset = preset
        await self._changed()

    def _apply_options(self) -> None:
        self.cycle_min = int(self.conf.get(CONF_CYCLE, DEFAULT_CYCLE_MIN))
        self.steps_per_cycle = max(1, self.cycle_min // STEP_MIN)
        self.w_energy, self.w_setback = SAVINGS_WEIGHTS.get(
            self.conf.get(CONF_SAVINGS, DEFAULT_SAVINGS),
            SAVINGS_WEIGHTS[DEFAULT_SAVINGS],
        )

    def option(self, key: str, default: Any) -> Any:
        return self.conf.get(key, default)

    async def async_set_option(self, key: str, value: Any) -> None:
        """Change a simple setup option live (savings, cycle, delays), no reload."""
        self.conf[key] = value
        self._apply_options()
        self.skip_reload = True
        self.hass.config_entries.async_update_entry(
            self.entry, options={**self.entry.options, key: value}
        )
        await self._changed()

    async def async_set_rule(self, key: str, value: Any) -> None:
        self.rules[key] = value
        await self._changed()

    async def async_set_office(self, **changes: Any) -> None:
        self.rules["office"] = {**self.rules["office"], **changes}
        await self._changed()

    async def async_set_office_day(self, weekday: int, on: bool) -> None:
        days = set(office_days(self.rules["office"]))
        days.add(weekday) if on else days.discard(weekday)
        await self.async_set_office(days=sorted(days))

    async def async_shared_changed(self) -> None:
        """Shared temperatures, out-of-office times or calendar rules changed."""
        await self._changed()

    @property
    def active_event(self) -> str | None:
        now = dt_util.now()
        for start, end, _, summary, _ in self._events:
            if start <= now < end:
                return summary
        return None

    @property
    def next_event(self) -> tuple[datetime, str] | None:
        now = dt_util.now()
        upcoming = [(start, summary) for start, _, _, summary, _ in self._events if start > now]
        return min(upcoming) if upcoming else None

    async def async_set_hvac_on(self, on: bool) -> None:
        self.hvac_on = on
        await self._changed()

    async def _changed(self) -> None:
        self._save()
        now = dt_util.now()
        await self._replan(now)
        await self._apply_valve(now)
        self._notify()

    # ---- the minute tick -------------------------------------------------

    async def _tick(self, now: datetime) -> None:
        minute_of_day = now.hour * 60 + now.minute
        if minute_of_day % STEP_MIN == 0:
            self._finish_step()
        self._sample(now)
        # Replan each cycle, and right away if there was no room temperature
        # at the last plan (sensors still starting after a restart).
        if minute_of_day % self.cycle_min == 0 or (
            self.plan is None
            and self.hvac_on
            and self.room_temp is not None
            and self.fallback_reason != FALLBACK_PLANNING_FAILED
        ):
            await self._replan(now)
        elif self.plan is not None and self.plan_start is not None:
            # Keep "next heating" current between replans: "now" while the
            # valve's share of the cycle runs, the next cycle once it is over.
            self.next_heating = self._next_heating(now, self.plan_start, self.plan)
        await self._apply_valve(now)
        if self.valve_open:
            self._bucket.open_ticks += 1
        self._notify()

    def _sample(self, now: datetime) -> None:
        self.room_temp = _mean(self._numbers(self.conf.get(CONF_ROOM_SENSORS, [])))
        self.floor_measured = _mean(self._numbers(self.conf.get(CONF_FLOOR_SENSORS, [])))
        outdoor = _mean(self._numbers([self.conf.get(CONF_OUTDOOR_SENSOR)]))
        weather = self._state(self.conf.get(CONF_WEATHER))
        if outdoor is None and weather is not None:
            outdoor = _float(weather.attributes.get("temperature"))
        if outdoor is not None:
            self.outdoor_temp = outdoor
        self.sun_now = self._sun_factor(now, _cloud(weather))

        # Windows
        open_now = any(
            (s := self._state(e)) is not None and s.state == "on"
            for e in self.conf.get(CONF_WINDOWS, [])
        )
        if open_now and self._window_since is None:
            self._window_since = now
        if not open_now and self._window_since is not None:
            self._window_since = None
            self._window_closed_at = now
        self.window_open = open_now
        delay = timedelta(minutes=self.conf.get(CONF_WINDOW_DELAY, DEFAULT_WINDOW_DELAY_MIN))
        self.window_holds_valve = open_now and now - self._window_since >= delay

        # Presence
        presence = self.conf.get(CONF_PRESENCE, [])
        if presence and self.rules["presence"] == PRESENCE_ON:
            home = any(_is_home(self._state(e)) for e in presence)
            if home:
                self._away_since = None
            elif self._away_since is None:
                self._away_since = now
            away_delay = timedelta(minutes=self.conf.get(CONF_AWAY_DELAY, DEFAULT_AWAY_DELAY_MIN))
            self.away = self._away_since is not None and now - self._away_since >= away_delay
        else:
            self.away = False

        # Into the running step
        b = self._bucket
        b.ticks += 1
        if self.room_temp is not None:
            b.room_sum += self.room_temp
            b.room_n += 1
        if self.outdoor_temp is not None:
            b.out_sum += self.outdoor_temp
            b.out_n += 1
        b.sun_sum += self.sun_now
        recently_open = self._window_closed_at is not None and now - self._window_closed_at < timedelta(
            minutes=LEARN_PAUSE_AFTER_WINDOW_MIN
        )
        if open_now or recently_open:
            b.learn_ok = False

    def _finish_step(self) -> None:
        b, self._bucket = self._bucket, _Bucket()
        enough = b.ticks and b.room_n >= MIN_STEP_COVERAGE * STEP_MIN and b.out_n > 0
        if not enough:
            self.model.forget_last()
            if not b.partial:
                self.learning_status = "paused: missing sensor data"
            return
        self.model.observe(
            room=b.room_sum / b.room_n,
            outdoor=b.out_sum / b.out_n,
            sun=b.sun_sum / b.ticks,
            duty=b.open_ticks / b.ticks,
            learn=b.learn_ok,
        )
        if not b.learn_ok:
            self.learning_status = "paused: window open"
        elif self.model.issues:
            self.learning_status = "implausible: using defaults"
        elif self.model.trusted:
            self.learning_status = "learned"
        else:
            self.learning_status = "learning"
        self._check_model()
        self._save()

    @property
    def issue_id(self) -> str:
        return f"implausible_model_{self.entry.entry_id}"

    def _check_model(self) -> None:
        """Raise a repair issue while the learned model is implausible, clear it once it isn't.

        The planner already falls back to the defaults then (model.params), so the room keeps
        heating; the issue tells the user the learned values are wrong and offers a reset.
        """
        issues = self.model.issues
        if not issues:
            ir.async_delete_issue(self.hass, DOMAIN, self.issue_id)
            return
        learned = self.model.learned()
        details = []
        if ISSUE_NO_HEAT_LOSS in issues:
            details.append(f"the room would keep its heat for {STEP_H / learned.a:.0f} h with the heating off")
        if ISSUE_NO_HEATING_EFFECT in issues:
            details.append(f"full heating would warm it by only {learned.heat_gain_k_per_h:.2f} K/h")
        if not ir.async_get(self.hass).async_get_issue(DOMAIN, self.issue_id):
            _LOGGER.warning("%s: learned model is implausible (%s)", self.entry.title, "; ".join(details))
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            self.issue_id,
            is_fixable=True,
            severity=ir.IssueSeverity.ERROR,
            translation_key="implausible_model",
            translation_placeholders={"room": self.entry.title, "details": "; ".join(details)},
            data={"entry_id": self.entry.entry_id},
        )

    async def async_reset_model(self) -> None:
        """Forget what the room learned; it plans with the defaults and learns again."""
        self.model.reset()
        self.learning_status = "learning"
        self._check_model()
        await self._store.async_save(self._data_to_save())
        now = dt_util.now()
        await self._replan(now)
        await self._apply_valve(now)
        self._notify()

    # ---- planning --------------------------------------------------------

    def _cycle_start(self, now: datetime) -> datetime:
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        minute_of_day = now.hour * 60 + now.minute
        return midnight + timedelta(minutes=minute_of_day - minute_of_day % self.cycle_min)

    async def _replan(self, now: datetime) -> None:
        if self._replanning:
            return
        self._replanning = True
        try:
            await self._refresh_inputs(now)
            room = self.room_temp
            start = self._cycle_start(now)
            if not self.hvac_on:
                self.fallback_reason = None
                self.plan, self.plan_start = None, start
                self.duty, self.open_minutes, self.next_heating = 0.0, 0, None
                return
            if room is None:
                self._fall_back(now, start, FALLBACK_NO_ROOM_TEMP)
                return
            steps = self._horizon(start, HORIZON_H)
            snapshot = RoomModel.from_dict(self.model.to_dict())
            plan: Plan = await self.hass.async_add_executor_job(
                snapshot.plan,
                room,
                steps,
                self.steps_per_cycle,
                self.w_energy,
                self.w_setback,
                self.floor_min,
                self._floor_offset(snapshot, room),
            )
            self.plan, self.plan_start = plan, start
            self.fallback_reason = None
            self.plan_targets = [step.target for step in steps]
            self.duty = sum(plan.duties[: self.steps_per_cycle]) / self.steps_per_cycle
            self.open_minutes = _open_minutes(self.duty, self.cycle_min)
            self.next_heating = self._next_heating(now, start, plan)

            long_steps = self._horizon(now, RETENTION_HORIZON_H)
            self.retention_h = await self.hass.async_add_executor_job(
                snapshot.hours_until,
                room,
                long_steps,
                0.0,
                lambda t: t <= room - RETENTION_DROP_K,
            )
        except Exception:  # never let a planning bug stop the heating loop
            _LOGGER.exception("Planning failed for %s", self.entry.title)
            start = self._cycle_start(now)
            if self.plan is None or self.plan_start != start:  # no plan for this cycle
                self._fall_back(now, start, FALLBACK_PLANNING_FAILED)
        finally:
            self._replanning = False

    def _fall_back(self, now: datetime, start: datetime, reason: str) -> None:
        """Run the valves at FALLBACK_DUTY instead of shutting them while there is no plan."""
        if reason != self.fallback_reason:
            _LOGGER.warning(
                "%s: %s, valves run at %d%%", self.entry.title, reason, round(100 * FALLBACK_DUTY)
            )
        self.fallback_reason = reason
        self.plan, self.plan_start = None, start
        self.duty = FALLBACK_DUTY
        # Never below the shortest switch time, which would round a short cycle to shut.
        self.open_minutes = max(_open_minutes(FALLBACK_DUTY, self.cycle_min), MIN_SWITCH_MIN)
        in_cycle = now < start + timedelta(minutes=self.open_minutes)
        self.next_heating = now if in_cycle else start + timedelta(minutes=self.cycle_min)

    def _next_heating(self, now: datetime, start: datetime, plan: Plan) -> datetime | None:
        if self.open_minutes and now < start + timedelta(minutes=self.open_minutes):
            return now
        spc = self.steps_per_cycle
        for idx in range(spc, len(plan.duties), spc):
            duty = sum(plan.duties[idx : idx + spc]) / spc
            when = start + timedelta(minutes=STEP_MIN * idx)
            if when > now and _open_minutes(duty, self.cycle_min):
                return when
        return None

    def _horizon(self, start: datetime, hours: int) -> list[StepInput]:
        steps = []
        for i in range(int(hours / STEP_H)):
            t = start + timedelta(minutes=STEP_MIN * i)
            mid = t + timedelta(minutes=STEP_MIN / 2)
            temp, cloud = self._forecast_at_time(mid)
            outdoor = temp if temp is not None else self.outdoor_temp
            kind = self._target_kind(t + timedelta(minutes=STEP_MIN))
            steps.append(
                StepInput(
                    outdoor=outdoor if outdoor is not None else 5.0,
                    sun=self._sun_factor(mid, cloud),
                    target=self.effective_targets[kind],
                    comfort=kind == TARGET_COMFORT,
                )
            )
        return steps

    def _target_kind(self, when: datetime) -> str:
        if self.preset == PRESET_COMFORT:
            return TARGET_COMFORT
        if self.preset == PRESET_ECO:
            return TARGET_ECO
        if self.preset == PRESET_AWAY:
            return TARGET_AWAY
        event = self._event_target(when)
        if event == MEANS_HOME:
            event = None  # at home: the schedule decides (presence still counts)
        presence_on = self.rules["presence"] == PRESENCE_ON
        if self.rules["combine"] == COMBINE_BOTH and presence_on:
            # Calendar counts only while nobody is home. Ahead of time, assume
            # the calendar is right.
            near_now = when <= dt_util.now() + timedelta(minutes=STEP_MIN)
            if event and (self.away or not near_now):
                return event
        else:
            found = [event] if event else []
            if presence_on and self.away:
                found.append(TARGET_LONG_AWAY if self._long_absence() else TARGET_AWAY)
            if found:
                return min(found, key=STRENGTH.index)
        if not self.rules["schedule"]:
            return TARGET_COMFORT
        return TARGET_COMFORT if self._schedule_on(when) else TARGET_ECO

    def _long_absence(self) -> bool:
        """Nobody home for at least the long-away hours."""
        return self._away_since is not None and dt_util.now() - self._away_since >= timedelta(
            hours=self._long_away_hours()
        )

    def _event_target(self, when: datetime) -> str | None:
        """Target from calendar events at that time: long away, away, eco."""
        long_away = timedelta(hours=self._long_away_hours())
        hits = set()
        for start, end, target, _, length in self._events:
            if start <= when < end:
                long = target == TARGET_AWAY and length >= long_away
                hits.add(TARGET_LONG_AWAY if long else target)
        if (office := self._office_target(when)) is not None:
            hits.add(office)
        if MEANS_HOME in hits:  # e.g. a home-office event: beats away and eco
            return MEANS_HOME
        if TARGET_LONG_AWAY in hits:
            return TARGET_LONG_AWAY
        if TARGET_AWAY in hits:
            return TARGET_AWAY
        return TARGET_ECO if TARGET_ECO in hits else None

    def _schedule_on(self, when: datetime) -> bool:
        local = dt_util.as_local(when)
        if self._schedule is not None:
            for block in self._schedule.get(WEEKDAYS[local.weekday()], []):
                start, end = _as_time(block.get("from")), _as_time(block.get("to"))
                if start is not None and end is not None and start <= local.time() < end:
                    return True
            return False
        # Fallback: the entity's state until its next change, then the opposite.
        state = self._state(self.rules["schedule"])
        if state is None:
            return True
        on = state.state == "on"
        next_event = state.attributes.get("next_event")
        if isinstance(next_event, str):
            next_event = dt_util.parse_datetime(next_event)
        if isinstance(next_event, datetime) and when >= next_event:
            return not on
        return on

    async def _refresh_inputs(self, now: datetime) -> None:
        schedule = self.rules["schedule"]
        if not schedule:
            self._schedule = None
        else:
            try:
                resp = await self.hass.services.async_call(
                    "schedule",
                    "get_schedule",
                    {"entity_id": schedule},
                    blocking=True,
                    return_response=True,
                )
                self._schedule = (resp or {}).get(schedule)
            except (HomeAssistantError, ValueError) as err:
                _LOGGER.debug("No schedule from %s: %s", schedule, err)
                self._schedule = None

        await self._refresh_events(now)

        weather = self.conf.get(CONF_WEATHER)
        if weather and (
            self._forecast_at is None
            or now - self._forecast_at > timedelta(minutes=FORECAST_MAX_AGE_MIN)
        ):
            try:
                resp = await self.hass.services.async_call(
                    "weather",
                    "get_forecasts",
                    {"entity_id": weather, "type": "hourly"},
                    blocking=True,
                    return_response=True,
                )
                rows = ((resp or {}).get(weather) or {}).get("forecast") or []
                forecast = []
                for row in rows:
                    when = dt_util.parse_datetime(str(row.get("datetime")))
                    if when is None:
                        continue
                    forecast.append((when, _float(row.get("temperature")), _cloud_of(row)))
                self._forecast = sorted(forecast, key=lambda r: r[0])
                self._forecast_at = now
            except (HomeAssistantError, ValueError) as err:
                _LOGGER.debug("No forecast from %s: %s", weather, err)

    def _office_target(self, when: datetime) -> str | None:
        """The fixed out-of-office times: days, leave, back."""
        office = self.office_rule
        days = office_days(office)
        local = dt_util.as_local(when)
        if local.weekday() not in days:
            return None
        leave, back = _as_time(office.get("leave")), _as_time(office.get("back"))
        if leave is None or back is None or not leave <= local.time() < back:
            return None
        return office.get("target", TARGET_ECO)

    async def _refresh_events(self, now: datetime) -> None:
        events = []
        end = now + timedelta(hours=RETENTION_HORIZON_H)
        shared = get_shared(self.hass)
        if shared is None or not self.rules["follow_calendars"]:
            self._events = []
            return
        for calendar in list(shared.rules["calendars"]):
            rule = shared.calendar_rule(calendar)
            if rule.get("target", CALENDAR_OFF) == CALENDAR_OFF:
                continue
            if self._state(calendar) is None:
                continue
            matchers = shared.calendar_matchers(calendar)
            try:
                resp = await self.hass.services.async_call(
                    "calendar",
                    "get_events",
                    {
                        "entity_id": calendar,
                        "start_date_time": (now - timedelta(days=1)).isoformat(),
                        "end_date_time": end.isoformat(),
                    },
                    blocking=True,
                    return_response=True,
                )
            except (HomeAssistantError, ValueError) as err:
                _LOGGER.debug("No events from %s: %s", calendar, err)
                continue
            for event in ((resp or {}).get(calendar) or {}).get("events", []):
                summary = str(event.get("summary") or "")
                start, stop = _event_time(event.get("start")), _event_time(event.get("end"))
                if start is None or stop is None:
                    continue
                for _, active_from, active_until, means in _matching_fields(summary, matchers):
                    target = rule["target"] if means == MEANS_DEFAULT else means
                    for a, b in _active_windows(start, stop, active_from, active_until):
                        if b > now:
                            events.append((a, b, target, summary, stop - start))
        self._events = sorted(events)

    def _forecast_at_time(self, when: datetime) -> tuple[float | None, float | None]:
        if not self._forecast:
            return None, None
        pick = self._forecast[0]
        for row in self._forecast:
            if row[0] <= when:
                pick = row
            else:
                break
        if when - pick[0] > timedelta(hours=3):  # past the end of the forecast
            return None, None
        return pick[1], pick[2]

    def _sun_factor(self, when: datetime, cloud: float | None) -> float:
        try:
            elevation = solar_elevation(self._observer, when)
        except (ValueError, TypeError):
            return 0.0
        clear = max(0.0, math.sin(math.radians(elevation)))
        if cloud is None:
            return clear * (1 - SUN_CLOUD_DAMPING / 2)
        return clear * (1 - SUN_CLOUD_DAMPING * min(max(cloud, 0), 100) / 100)

    # ---- valves ----------------------------------------------------------

    async def _apply_valve(self, now: datetime) -> None:
        start = self.plan_start or self._cycle_start(now)
        in_cycle = (now - start).total_seconds() / 60
        want_open = (
            self.hvac_on
            and not self.window_holds_valve
            and in_cycle < self.open_minutes
        )
        mismatch = any(not self._matches(s, want_open) for s in self._valve_states())
        due = self._last_command is None or now - self._last_command >= RECOMMAND_AFTER
        if want_open == self.valve_open and not (mismatch and due):
            return
        self.valve_open = want_open
        self._last_command = now
        for state in self._valve_states():
            await self._command(state, want_open)

    def _valve_states(self) -> list[State]:
        return [
            s
            for e in self.conf.get(CONF_VALVES, [])
            if (s := self._state(e)) is not None and s.state not in UNUSABLE
        ]

    def _setpoint(self, state: State, want_open: bool) -> float:
        if want_open:
            value = self.conf.get(CONF_OPEN_SETPOINT) or state.attributes.get("max_temp", 30)
        else:
            value = self.conf.get(CONF_CLOSED_SETPOINT) or state.attributes.get("min_temp", 5)
        return float(value)

    def _matches(self, state: State, want_open: bool) -> bool:
        """Whether a valve already is where the controller wants it."""
        if state.domain == "valve":
            return state.state in (("open", "opening") if want_open else ("closed", "closing"))
        return _float(state.attributes.get("temperature")) == self._setpoint(state, want_open)

    async def _command(self, state: State, want_open: bool) -> None:
        try:
            if state.domain == "valve":
                # A plain valve entity, e.g. the DIY valve head over Matter.
                await self.hass.services.async_call(
                    "valve",
                    "open_valve" if want_open else "close_valve",
                    {"entity_id": state.entity_id},
                    blocking=True,
                )
                return
            if state.state != "heat" and "heat" in state.attributes.get("hvac_modes", []):
                await self.hass.services.async_call(
                    "climate",
                    "set_hvac_mode",
                    {"entity_id": state.entity_id, "hvac_mode": "heat"},
                    blocking=True,
                )
            await self.hass.services.async_call(
                "climate",
                "set_temperature",
                {"entity_id": state.entity_id, "temperature": self._setpoint(state, want_open)},
                blocking=True,
            )
        except HomeAssistantError as err:
            _LOGGER.warning("Could not set %s: %s", state.entity_id, err)

    # ---- helpers ---------------------------------------------------------

    def _state(self, entity_id: str | None) -> State | None:
        return self.hass.states.get(entity_id) if entity_id else None

    def _numbers(self, entity_ids: list[str | None]) -> list[float]:
        """Temperatures of sensors and thermostats (their current temperature)."""
        values = []
        for entity_id in entity_ids:
            state = self._state(entity_id)
            if state is None:
                continue
            raw = (
                state.attributes.get("current_temperature")
                if state.domain == "climate"
                else state.state
            )
            if (value := _float(raw)) is not None:
                values.append(value)
        return values

    def plan_forecast(self) -> list[dict]:
        """Hourly predicted temperature and valve duty for the attributes."""
        if self.plan is None or self.plan_start is None:
            return []
        per_hour = int(1 / STEP_H)
        rows = []
        for i in range(per_hour - 1, len(self.plan.temps), per_hour):
            duties = self.plan.duties[i - per_hour + 1 : i + 1]
            rows.append(
                {
                    "time": (self.plan_start + timedelta(minutes=STEP_MIN * (i + 1))).isoformat(),
                    "temperature": round(self.plan.temps[i], 2),
                    "floor": round(self.plan.floors[i], 2) if i < len(self.plan.floors) else None,
                    "valve": round(100 * sum(duties) / len(duties)),
                    "target": self.plan_targets[i] if i < len(self.plan_targets) else None,
                }
            )
        return rows


def _open_minutes(duty: float, cycle_min: int) -> int:
    minutes = round(duty * cycle_min)
    if minutes < MIN_SWITCH_MIN:
        return 0
    if minutes > cycle_min - MIN_SWITCH_MIN:
        return cycle_min
    return minutes


def _float(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _cloud_of(row: dict) -> float | None:
    cloud = _float(row.get("cloud_coverage"))
    if cloud is not None:
        return cloud
    return CONDITION_CLOUD.get(row.get("condition"))


def _cloud(weather: State | None) -> float | None:
    if weather is None:
        return None
    return _cloud_of({"cloud_coverage": weather.attributes.get("cloud_coverage"), "condition": weather.state})


def _is_home(state: State | None) -> bool:
    if state is None:
        return False
    if state.domain == "zone":
        return (_float(state.state) or 0) > 0
    return state.state in HOME_STATES


def _matching_fields(
    summary: str, matchers: list[tuple[str, str, str, str]]
) -> list[tuple[str, str, str, str]]:
    """Every event-name field the event matches. No fields: every event, own times."""
    if not matchers:
        return [("", *EVENT_TIMES_DEFAULT, MEANS_DEFAULT)]
    text = summary.lower()
    return [m for m in matchers if filter_matches(m[0], text)]


def filter_matches(expression: str, text: str) -> bool:
    """One event-name field against an event title (both lower case).

    "," separates alternatives (OR), "&" joins words that must all appear
    (AND), "!" in front of a word means it must not appear (NOT). Words match
    whole, any case: "sd & !homeoffice, s1".
    """

    def present(word: str) -> bool:
        return re.search(rf"(?<!\w){re.escape(word)}(?!\w)", text) is not None

    for alternative in expression.split(","):
        terms = [t.strip() for t in alternative.split("&") if t.strip()]
        if not terms:
            continue
        if all(
            (not present(t[1:].strip())) if t.startswith("!") else present(t) for t in terms
        ):
            return True
    return False


def _active_windows(
    start: datetime, stop: datetime, active_from: str, active_until: str
) -> list[tuple[datetime, datetime]]:
    """When a matching event counts.

    Equal from/until: the event's own start and end. Otherwise the window on
    each day of an all-day or day-long event, or on the start day of a shorter
    one (so a night shift counts once); until before from runs past midnight.
    """
    t_from, t_until = _as_time(active_from), _as_time(active_until)
    if t_from is None or t_until is None or t_from == t_until:
        return [(start, stop)]
    all_day = start.time() == time.min and stop.time() == time.min
    all_day = all_day or stop - start >= timedelta(days=1)
    windows = []
    day = start.date()
    last = (stop - timedelta(microseconds=1)).date() if all_day else day
    while day <= last:
        a = dt_util.as_local(datetime.combine(day, t_from, tzinfo=start.tzinfo))
        b = dt_util.as_local(datetime.combine(day, t_until, tzinfo=start.tzinfo))
        if b <= a:
            b += timedelta(days=1)
        windows.append((a, b))
        day += timedelta(days=1)
    return windows


def _event_time(value: Any) -> datetime | None:
    """Calendar start/end: a datetime, or a date for all-day events."""
    if isinstance(value, datetime):
        return dt_util.as_local(value)
    text = str(value or "")
    if "T" in text or " " in text:
        parsed = dt_util.parse_datetime(text)
        return dt_util.as_local(parsed) if parsed else None
    day = dt_util.parse_date(text)
    return dt_util.start_of_local_day(day) if day else None


def _as_time(value: Any) -> time | None:
    if isinstance(value, time):
        return value
    if isinstance(value, str):
        if value.startswith("24:"):
            return time.max
        try:
            return time.fromisoformat(value)
        except ValueError:
            return None
    return None
