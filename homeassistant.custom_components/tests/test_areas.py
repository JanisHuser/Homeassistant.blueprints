"""Picking a room's entities from its areas (no Home Assistant needed)."""

from __future__ import annotations

import importlib
from pathlib import Path
import sys
import types

# Load the modules without the package's __init__ (that one needs Home Assistant).
_pkg = types.ModuleType("sfh")
_pkg.__path__ = [str(Path(__file__).resolve().parent.parent / "smart_floor_heating")]
sys.modules.setdefault("sfh", _pkg)
areas = importlib.import_module("sfh.areas")
C = areas.Candidate


def test_sorts_valves_sensors_floor_and_windows():
    found = areas.sort_area_entities(
        [
            C("climate.kitchen_valve", "climate", None, "dev_valve", "Valve"),
            C("sensor.kitchen_valve_temperature", "sensor", "temperature", "dev_valve", "Valve temperature"),
            C("sensor.kitchen_temperature", "sensor", "temperature", "dev_th", "Temperature"),
            C("sensor.living_boden", "sensor", "temperature", "dev_fl", "Bodentemperatur"),
            C("sensor.kitchen_humidity", "sensor", "humidity", "dev_th", "Humidity"),
            C("binary_sensor.kitchen_window", "binary_sensor", "window", "dev_w", "Window"),
            C("binary_sensor.motion", "binary_sensor", "motion", "dev_m", "Motion"),
            C("valve.living_circuit", "valve", None, None, "Circuit"),
        ]
    )
    assert found["valves"] == ["climate.kitchen_valve", "valve.living_circuit"]
    assert found["room_sensors"] == ["sensor.kitchen_temperature"]
    assert found["floor_sensors"] == ["sensor.living_boden"]
    assert found["windows"] == ["binary_sensor.kitchen_window"]


def test_merge_adds_without_removing_or_duplicating():
    current = {"valves": ["climate.a"], "room_sensors": ["sensor.a"], "cycle": 60}
    found = {"valves": ["climate.a", "climate.b"], "room_sensors": [], "windows": ["binary_sensor.w"]}
    merged = areas.merge_area_entities(current, found)
    assert merged["valves"] == ["climate.a", "climate.b"]
    assert merged["room_sensors"] == ["sensor.a"]
    assert merged["windows"] == ["binary_sensor.w"]
    assert merged["floor_sensors"] == []
    assert merged["cycle"] == 60
