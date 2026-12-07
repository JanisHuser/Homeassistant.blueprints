"""Comfort, eco and away temperatures, delays and the floor minimum."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import EntityCategory, UnitOfTemperature, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import SmartFloorHeatingEntry
from .const import (
    CONF_AWAY_DELAY,
    CONF_WINDOW_DELAY,
    DEFAULT_AWAY_DELAY_MIN,
    DEFAULT_WINDOW_DELAY_MIN,
    FLOOR_MIN_MAX,
    FLOOR_MIN_OFF,
    TARGET_AWAY,
    TARGET_COMFORT,
    TARGET_ECO,
    TARGET_LONG_AWAY,
    TEMP_MAX,
    TEMP_MIN,
)
from .entity import RoomEntity
from .shared import SharedSettings


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SmartFloorHeatingEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    controller = entry.runtime_data  # a room, or the shared defaults
    entities: list[NumberEntity] = [
        *(
            TargetNumber(controller, kind)
            for kind in (TARGET_COMFORT, TARGET_ECO, TARGET_AWAY, TARGET_LONG_AWAY)
        ),
        LongAwayHours(controller),
    ]
    if not isinstance(controller, SharedSettings):
        entities += [
            DelayNumber(controller, CONF_WINDOW_DELAY, DEFAULT_WINDOW_DELAY_MIN, 240),
            DelayNumber(controller, CONF_AWAY_DELAY, DEFAULT_AWAY_DELAY_MIN, 1440),
            FloorMinNumber(controller),
        ]
    async_add_entities(entities)


class TargetNumber(RoomEntity, NumberEntity):
    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = TEMP_MIN
    _attr_native_max_value = TEMP_MAX
    _attr_native_step = 0.5
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS

    def __init__(self, controller, kind: str) -> None:
        super().__init__(controller, f"{kind}_temp")
        self.kind = kind
        self._attr_translation_key = f"{kind}_temp"

    @property
    def native_value(self) -> float:
        return self.controller.targets[self.kind]

    async def async_set_native_value(self, value: float) -> None:
        await self.controller.async_set_target(self.kind, value)


class LongAwayHours(RoomEntity, NumberEntity):
    """How long a calendar away event (or nobody home) must last for long away."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 4
    _attr_native_max_value = 336
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfTime.HOURS
    _attr_translation_key = "long_away_hours"

    def __init__(self, controller) -> None:
        super().__init__(controller, "long_away_hours")

    @property
    def native_value(self) -> float:
        return float(self.controller.rules["long_away_h"])

    async def async_set_native_value(self, value: float) -> None:
        await self.controller.async_set_rule("long_away_h", value)


class DelayNumber(RoomEntity, NumberEntity):
    """A room setup option in minutes (window delay, away delay)."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 0
    _attr_native_step = 5
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES

    def __init__(self, controller, key: str, default: int, maximum: int) -> None:
        super().__init__(controller, key)
        self.key, self.default = key, default
        self._attr_native_max_value = maximum
        self._attr_translation_key = key

    @property
    def native_value(self) -> float:
        return float(self.controller.option(self.key, self.default))

    async def async_set_native_value(self, value: float) -> None:
        await self.controller.async_set_option(self.key, int(value))


class FloorMinNumber(RoomEntity, NumberEntity):
    """The floor never cools below this, whatever the room target; 0 = off."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = FLOOR_MIN_OFF
    _attr_native_max_value = FLOOR_MIN_MAX
    _attr_native_step = 0.5
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_translation_key = "floor_min_temp"

    def __init__(self, controller) -> None:
        super().__init__(controller, "floor_min_temp")

    @property
    def native_value(self) -> float:
        return float(self.controller.rules.get("floor_min", FLOOR_MIN_OFF))

    async def async_set_native_value(self, value: float) -> None:
        await self.controller.async_set_rule("floor_min", value)
