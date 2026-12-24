"""What is ticked when the made-up house is connected."""

from typing import Any

# Everything the first list offers, by kind.
SEE: dict[str, list[str]] = {
    "water": ["kitchen_leak", "heater_leak", "laundry_leak"],
    "valve": ["water"],
    "humidity": ["bedroom_humidity", "closet_humidity"],
    "temperature": ["bedroom_temperature"],
    "thermostat": ["hallway", "upstairs"],
    "power": ["power"],
    "connection": ["internet"],
    "garage": ["garage"],
    "gate": ["gate"],
    "light": ["porch", "living", "garden"],
    "shade": ["shade"],
    "camera": ["driveway"],
    "battery": ["kitchen_battery", "heater_battery"],
}
# The garden light can be seen, and not switched.
SWITCH: dict[str, Any] = {
    "light": ["porch", "living"],
    "thermostat": ["hallway", "upstairs"],
    "valve": ["water"],
    "low": 60,
    "high": 82,
}
