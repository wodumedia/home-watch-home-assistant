"""Constants of the Home Watch add-on."""

DOMAIN = "home_watch"

ADDON_VERSION = "1.0.0"
MINIMUM_HOME_ASSISTANT = "2026.12.2"
DEFAULT_ADDRESS = "https://app.homewatch.wodu.cloud"

# Kept from the pairing (config entry data).
CONF_HOUSE = "house"
CONF_PRIVATE_KEY = "private_key"
CONF_KEY_ID = "key_id"
CONF_APP_KEY = "app_key"
CONF_COMPANY = "company"
CONF_HOME = "home"

# Ticked in the house (config entry options).
CONF_SEE = "see"
CONF_SWITCH = "switch"
CONF_LOW = "low"
CONF_HIGH = "high"
CONF_LIMIT_UNIT = "limit_unit"

MAX_DEVICES = 300

# Fired in Home Assistant for every command that is carried out.
EVENT_COMMAND = f"{DOMAIN}_command"

ISSUE_NOT_KNOWN = "not_known"
ISSUE_TOO_OLD = "too_old"
