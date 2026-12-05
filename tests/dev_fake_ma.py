"""Run the fake Music Assistant from the tests as a standalone server for the dev HA.

    python3 tests/dev_fake_ma.py [--port 18095]

Prints the token to paste into the "Enter a token manually" step.
"""
import argparse
import sys
from pathlib import Path

from aiohttp import web

sys.path.insert(0, str(Path(__file__).parent))
from fake_ma import TOKEN, FakeMa  # noqa: E402

parser = argparse.ArgumentParser()
parser.add_argument("--port", type=int, default=18095)
args = parser.parse_args()
fake = FakeMa()
print(f"fake Music Assistant on :{args.port}, token: {TOKEN}", flush=True)
web.run_app(fake.app(), host="0.0.0.0", port=args.port, print=None)
