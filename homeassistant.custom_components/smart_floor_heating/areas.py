"""Pick a room's entities from Home Assistant areas.

A room can span several areas: rooms that share their air (an open kitchen and
living room) must be one room, or the warmer one keeps the other's valve shut.
This module has no Home Assistant code; the config flow collects the entities.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .const import CONF_FLOOR_SENSORS, CONF_ROOM_SENSORS, CONF_VALVES, CONF_WINDOWS

VALVE_DOMAINS = ("climate", "valve")
WINDOW_CLASSES = {"window", "door", "opening", "garage_door"}
# A temperature sensor with one of these words in its name measures the floor.
FLOOR_WORDS = ("floor", "boden", "estrich", "screed")
AREA_KEYS = (CONF_VALVES, CONF_ROOM_SENSORS, CONF_FLOOR_SENSORS, CONF_WINDOWS)


@dataclass(frozen=True)
class Candidate:
    """An entity in one of the room's areas."""

    entity_id: str
    domain: str
    device_class: str | None
    device_id: str | None
    name: str


def sort_area_entities(candidates: list[Candidate]) -> dict[str, list[str]]:
    """Valves, room sensors, floor sensors and windows among the candidates.

    Temperature sensors of a valve's own device are left out: valve heads on the
    manifold measure the manifold, not the room.
    """
    valves = [c for c in candidates if c.domain in VALVE_DOMAINS]
    valve_devices = {c.device_id for c in valves if c.device_id}
    found: dict[str, list[str]] = {key: [] for key in AREA_KEYS}
    found[CONF_VALVES] = [c.entity_id for c in valves]
    for c in candidates:
        if c.domain == "sensor" and c.device_class == "temperature":
            if c.device_id in valve_devices:
                continue
            name = c.name.lower()
            floor = any(word in name for word in FLOOR_WORDS)
            found[CONF_FLOOR_SENSORS if floor else CONF_ROOM_SENSORS].append(c.entity_id)
        elif c.domain == "binary_sensor" and c.device_class in WINDOW_CLASSES:
            found[CONF_WINDOWS].append(c.entity_id)
    return {key: sorted(ids) for key, ids in found.items()}


def merge_area_entities(current: dict[str, Any], found: dict[str, list[str]]) -> dict[str, Any]:
    """The current values with the found entities added; nothing is removed."""
    merged = dict(current)
    for key in AREA_KEYS:
        have = list(current.get(key) or [])
        merged[key] = have + [e for e in found.get(key, []) if e not in have]
    return merged
