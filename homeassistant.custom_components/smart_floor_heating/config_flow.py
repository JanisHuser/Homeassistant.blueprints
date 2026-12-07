"""UI setup: one config entry per room."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import selector

from .areas import Candidate, merge_area_entities, sort_area_entities

from .const import (
    CONF_AREAS,
    CONF_AWAY_DELAY,
    CONF_KIND,
    KIND_SHARED,
    SHARED_TITLE,
    CONF_AWAY_TEMP,
    CONF_CLOSED_SETPOINT,
    CONF_COMFORT_TEMP,
    CONF_CYCLE,
    CONF_ECO_TEMP,
    CONF_FLOOR_SENSORS,
    CONF_NAME,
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
    CYCLE_CHOICES_MIN,
    DEFAULT_AWAY_DELAY_MIN,
    DEFAULT_AWAY_TEMP,
    DEFAULT_COMFORT_TEMP,
    DEFAULT_CYCLE_MIN,
    DEFAULT_ECO_TEMP,
    DEFAULT_SAVINGS,
    DEFAULT_WINDOW_DELAY_MIN,
    DOMAIN,
    SAVINGS_WEIGHTS,
    TEMP_MAX,
    TEMP_MIN,
)

OPTIONAL_ENTITY_KEYS = (
    CONF_WEATHER,
    CONF_OUTDOOR_SENSOR,
    CONF_SCHEDULE,
    CONF_OPEN_SETPOINT,
    CONF_CLOSED_SETPOINT,
)


def _temp(default: float | None = None) -> selector.NumberSelector:
    return selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=TEMP_MIN if default is not None else 4.5,
            max=TEMP_MAX if default is not None else 30.5,
            step=0.5,
            unit_of_measurement="°C",
            mode=selector.NumberSelectorMode.BOX,
        )
    )


def _minutes(maximum: int) -> selector.NumberSelector:
    return selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=0, max=maximum, step=5, unit_of_measurement="min",
            mode=selector.NumberSelectorMode.BOX,
        )
    )


def _schema(values: dict[str, Any], with_temps: bool) -> vol.Schema:
    def opt(key: str, default: Any = None) -> vol.Optional:
        value = values.get(key, default)
        if value is None:
            return vol.Optional(key)
        return vol.Optional(key, description={"suggested_value": value})

    fields: dict[Any, Any] = {
        vol.Required(CONF_VALVES, default=values.get(CONF_VALVES, [])): selector.EntitySelector(
            selector.EntitySelectorConfig(domain=["climate", "valve"], multiple=True)
        ),
        vol.Required(
            CONF_ROOM_SENSORS, default=values.get(CONF_ROOM_SENSORS, [])
        ): selector.EntitySelector(
            selector.EntitySelectorConfig(
                filter=[
                    selector.EntityFilterSelectorConfig(
                        domain="sensor", device_class="temperature"
                    ),
                    selector.EntityFilterSelectorConfig(domain="climate"),
                ],
                multiple=True,
            )
        ),
        vol.Optional(
            CONF_FLOOR_SENSORS, default=values.get(CONF_FLOOR_SENSORS, [])
        ): selector.EntitySelector(
            selector.EntitySelectorConfig(
                domain="sensor", device_class="temperature", multiple=True
            )
        ),
        opt(CONF_WEATHER): selector.EntitySelector(
            selector.EntitySelectorConfig(domain="weather")
        ),
        opt(CONF_OUTDOOR_SENSOR): selector.EntitySelector(
            selector.EntitySelectorConfig(domain="sensor", device_class="temperature")
        ),
        vol.Optional(CONF_WINDOWS, default=values.get(CONF_WINDOWS, [])): selector.EntitySelector(
            selector.EntitySelectorConfig(domain="binary_sensor", multiple=True)
        ),
        vol.Optional(
            CONF_WINDOW_DELAY, default=values.get(CONF_WINDOW_DELAY, DEFAULT_WINDOW_DELAY_MIN)
        ): _minutes(240),
        vol.Optional(CONF_PRESENCE, default=values.get(CONF_PRESENCE, [])): selector.EntitySelector(
            selector.EntitySelectorConfig(
                domain=["person", "device_tracker", "binary_sensor", "input_boolean", "group", "zone"],
                multiple=True,
            )
        ),
        vol.Optional(
            CONF_AWAY_DELAY, default=values.get(CONF_AWAY_DELAY, DEFAULT_AWAY_DELAY_MIN)
        ): _minutes(1440),
    }
    if with_temps:  # first setup only; afterwards the dashboard's selects
        fields |= {
            opt(CONF_SCHEDULE): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="schedule")
            ),
            vol.Required(
                CONF_COMFORT_TEMP, default=values.get(CONF_COMFORT_TEMP, DEFAULT_COMFORT_TEMP)
            ): _temp(DEFAULT_COMFORT_TEMP),
            vol.Required(
                CONF_ECO_TEMP, default=values.get(CONF_ECO_TEMP, DEFAULT_ECO_TEMP)
            ): _temp(DEFAULT_ECO_TEMP),
            vol.Required(
                CONF_AWAY_TEMP, default=values.get(CONF_AWAY_TEMP, DEFAULT_AWAY_TEMP)
            ): _temp(DEFAULT_AWAY_TEMP),
        }
    fields |= {
        vol.Required(
            CONF_SAVINGS, default=values.get(CONF_SAVINGS, DEFAULT_SAVINGS)
        ): selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=list(SAVINGS_WEIGHTS), translation_key=CONF_SAVINGS
            )
        ),
        vol.Required(
            CONF_CYCLE, default=str(values.get(CONF_CYCLE, DEFAULT_CYCLE_MIN))
        ): selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=[str(m) for m in CYCLE_CHOICES_MIN], translation_key=CONF_CYCLE
            )
        ),
        opt(CONF_OPEN_SETPOINT): _temp(),
        opt(CONF_CLOSED_SETPOINT): _temp(),
    }
    return vol.Schema(fields)


def _areas_schema(values: dict[str, Any], with_name: bool) -> vol.Schema:
    fields: dict[Any, Any] = {}
    if with_name:
        fields[vol.Optional(CONF_NAME, default=values.get(CONF_NAME, ""))] = selector.TextSelector()
    fields[vol.Optional(CONF_AREAS, default=values.get(CONF_AREAS, []))] = selector.AreaSelector(
        selector.AreaSelectorConfig(multiple=True)
    )
    return vol.Schema(fields)


def _area_entities(hass: HomeAssistant, area_ids: list[str]) -> dict[str, list[str]]:
    """Valves, sensors and windows in the areas (own area, or their device's)."""
    if not area_ids:
        return {}
    devices = dr.async_get(hass)
    candidates = []
    for reg in er.async_get(hass).entities.values():
        if reg.disabled_by or reg.entity_category or reg.platform == DOMAIN:
            continue
        area = reg.area_id
        if area is None and reg.device_id and (device := devices.async_get(reg.device_id)):
            area = device.area_id
        if area not in area_ids:
            continue
        state = hass.states.get(reg.entity_id)
        device_class = reg.device_class or reg.original_device_class
        if device_class is None and state is not None:
            device_class = state.attributes.get("device_class")
        candidates.append(
            Candidate(
                entity_id=reg.entity_id,
                domain=reg.domain,
                device_class=device_class,
                device_id=reg.device_id,
                name=" ".join(filter(None, (reg.name, reg.original_name, reg.entity_id))),
            )
        )
    return sort_area_entities(candidates)


def _area_names(hass: HomeAssistant, area_ids: list[str]) -> str:
    areas = ar.async_get(hass)
    return " + ".join(a.name for i in area_ids if (a := areas.async_get_area(i)) is not None)


def _valve_in_use(hass: HomeAssistant, valves: list[str], own_entry_id: str | None) -> dict[str, str] | None:
    """A valve another room already drives: two rooms would fight over it."""
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.entry_id == own_entry_id or entry.data.get(CONF_KIND) == KIND_SHARED:
            continue
        for valve in valves:
            if valve in entry.options.get(CONF_VALVES, []):
                return {"valve": valve, "room": entry.title}
    return None


def _clean(user_input: dict[str, Any]) -> dict[str, Any]:
    data = dict(user_input)
    data[CONF_CYCLE] = int(data[CONF_CYCLE])
    for key in OPTIONAL_ENTITY_KEYS:
        if not data.get(key):
            data.pop(key, None)
    return data


class SmartFloorHeatingConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._name = ""
        self._areas: list[str] = []

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Name and areas. Several areas make one room of rooms that share their air."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._areas = list(user_input.get(CONF_AREAS) or [])
            self._name = (user_input.get(CONF_NAME) or "").strip() or _area_names(self.hass, self._areas)
            if self._name:
                return await self.async_step_entities()
            errors["base"] = "missing_name"
        return self.async_show_form(
            step_id="user", data_schema=_areas_schema(user_input or {}, with_name=True), errors=errors
        )

    async def async_step_entities(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        placeholders = {"name": self._name, "valve": "", "room": ""}
        if user_input is not None:
            in_use = _valve_in_use(self.hass, user_input.get(CONF_VALVES, []), None)
            if not user_input.get(CONF_VALVES) or not user_input.get(CONF_ROOM_SENSORS):
                errors["base"] = "missing_entities"
            elif in_use:
                errors["base"] = "valve_in_use"
                placeholders |= in_use
            else:
                await self.async_set_unique_id(self._name.lower())
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=self._name,
                    data={CONF_NAME: self._name},
                    options={**_clean(user_input), CONF_AREAS: self._areas},
                )
        values = user_input or merge_area_entities({}, _area_entities(self.hass, self._areas))
        return self.async_show_form(
            step_id="entities",
            data_schema=_schema(values, with_temps=True),
            errors=errors,
            description_placeholders=placeholders,
        )

    async def async_step_import(self, data: dict[str, Any]) -> ConfigFlowResult:
        """The shared calendar entry, created by the integration itself."""
        await self.async_set_unique_id(KIND_SHARED)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title=SHARED_TITLE, data={CONF_KIND: KIND_SHARED})

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return SmartFloorHeatingOptionsFlow()

    @classmethod
    @callback
    def async_supports_options_flow(cls, config_entry: ConfigEntry) -> bool:
        return config_entry.data.get(CONF_KIND) != KIND_SHARED


class SmartFloorHeatingOptionsFlow(OptionsFlow):
    """Change areas, entities and behaviour.

    Temperatures, schedule, calendars and out-of-office times are set with the
    room's entities, so they can sit on a dashboard.
    """

    def __init__(self) -> None:
        self._areas: list[str] = []

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The room's areas. Entities of newly added areas are added to the lists."""
        if user_input is not None:
            self._areas = list(user_input.get(CONF_AREAS) or [])
            return await self.async_step_entities()
        return self.async_show_form(
            step_id="init", data_schema=_areas_schema(dict(self.config_entry.options), with_name=False)
        )

    async def async_step_entities(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        current = dict(self.config_entry.options)
        errors: dict[str, str] = {}
        placeholders = {"valve": "", "room": ""}
        if user_input is not None:
            in_use = _valve_in_use(
                self.hass, user_input.get(CONF_VALVES, []), self.config_entry.entry_id
            )
            if not user_input.get(CONF_VALVES) or not user_input.get(CONF_ROOM_SENSORS):
                errors["base"] = "missing_entities"
            elif in_use:
                errors["base"] = "valve_in_use"
                placeholders |= in_use
            else:
                kept = {
                    k: current[k]
                    for k in (CONF_COMFORT_TEMP, CONF_ECO_TEMP, CONF_AWAY_TEMP, CONF_SCHEDULE)
                    if k in current
                }
                return self.async_create_entry(
                    data={**kept, **_clean(user_input), CONF_AREAS: self._areas}
                )
        new_areas = [a for a in self._areas if a not in current.get(CONF_AREAS, [])]
        values = user_input or merge_area_entities(current, _area_entities(self.hass, new_areas))
        return self.async_show_form(
            step_id="entities",
            data_schema=_schema(values, with_temps=False),
            errors=errors,
            description_placeholders=placeholders,
        )
