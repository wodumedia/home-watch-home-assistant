"""Shows in the activity list of Home Assistant what the app did."""

from collections.abc import Callable

from homeassistant.core import Event, HomeAssistant, callback

from .const import DOMAIN, EVENT_COMMAND

WORDS = {
    "turn_on": "switched it on",
    "turn_off": "switched it off",
    "set_temperature": "set the temperature",
    "close_valve": "closed the water",
}


@callback
def async_describe_events(
    hass: HomeAssistant,
    async_describe_event: Callable[[str, str, Callable[[Event], dict[str, str]]], None],
) -> None:
    """Describe the commands."""

    @callback
    def describe(event: Event) -> dict[str, str]:
        service = event.data["service"].partition(".")[2]
        return {
            "name": "Home Watch",
            "message": WORDS.get(service, service),
            "entity_id": event.data["entity_id"],
        }

    async_describe_event(DOMAIN, EVENT_COMMAND, describe)
