"""Make the HA-independent core importable as ``core`` without Home Assistant."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_components" / "sendspin_sync"))
