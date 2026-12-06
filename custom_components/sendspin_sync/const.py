"""Constants for sendspin_sync."""

DOMAIN = "sendspin_sync"
VERSION = "0.3.3"

CONF_URL = "url"
CONF_TOKEN = "token"
# True when this integration created the MA token (revoked when the entry is removed)
CONF_TOKEN_CREATED = "token_created"
CONF_SIGNAL_BASE_URL = "signal_base_url"
CONF_SCAN_INTERVAL = "scan_interval"

DEFAULT_URL = "http://localhost:8095"
DEFAULT_SCAN_INTERVAL = 30
MIN_SCAN_INTERVAL = 5
MAX_SCAN_INTERVAL = 3600

STATIC_URL = "/sendspin_sync_static"
CARD_FILE = "sendspin-sync-card.js"

SERVICE_START = "start_session"
SERVICE_SOLO = "solo"
SERVICE_VOLUME = "set_volume"
SERVICE_STOP = "stop_session"
SERVICE_REFRESH = "refresh"
