# Contributing / development

Never develop against a Home Assistant you rely on. Everything below runs on
your own machine.

## Dev loop

Requirements: Docker, Node 22+, Python 3.13+ (numpy for the signal tests).

```sh
make dev            # dev HA on http://localhost:8123 (user dev, new random password printed), fake Music Assistant
make dev-restart    # after Python changes (a container restart takes seconds)
make dev-logs
make dev-down       # stop; make dev-reset also deletes .dev/
```

`make dev` starts a pinned Home Assistant version (`HA_VERSION`, default
2026.11.3) with its config in `.dev/ha-config` (gitignored) and
`custom_components/sendspin_sync` bind-mounted read-only from the repo. The first
start onboards a `dev` user, connects the integration to the fake Music Assistant
(`tests/fake_ma.py`, two sync groups, three players) and adds a "Sendspin dev"
dashboard with the card. Onboarding runs before the port is published, the port is
bound to 127.0.0.1, and every `up` sets a new random password for `dev` and prints
it. `DEV_DIR`, `DEV_PREFIX` and `DEV_PORT` run a second, independent dev HA.

**Card changes need no restart:** the card is served without cache headers and its
URL carries the integration version plus a hash of the frontend files, and the card
loads `sync-math.js` with the same query. Edit, then hard-refresh the browser
(Ctrl+Shift+R). `localhost` is a secure context, so the microphone works there.

### Real Music Assistant

```sh
make dev-real       # dev HA for the real Music Assistant, still bound to localhost
scripts/dev.sh up real --lan   # bound to all interfaces (or DEV_LAN=1), so MA on another host can fetch the signal
```

Then add the integration in the dev HA with *Log in with Music Assistant*.

**Real Music Assistant means real speakers.** Never start a test signal, solo or
calibration unless someone is present and agrees. For the calibration, Music
Assistant must be able to download the test signal from the dev HA (set the HA URL
in the integration options; a firewall between Music Assistant and your machine may
block it).

## Tests

```sh
make test-py        # MA client, login/token exchange, session save/restore, models, signals (mocked MA)
make test-js        # delay math, noise robustness, walk simulation, signal comparison (PYTHON=<python with numpy>)
make test-ha        # config flows, entities, services, views in a throwaway HA container
scripts/card-e2e.sh musical   # calibration wizard in headless Chromium with a synthetic room
node tests/js/signal-compare.mjs   # prints the signal comparison table
```

## Icon

The icon source is `assets/brand/icon.svg`. `scripts/render-icon.sh` renders it
to `custom_components/sendspin_sync/brand/icon.png` (256 px) and `icon@2x.png`
(512 px) and optimises them losslessly (needs nix).

## Releases

1. Bump `version` in `custom_components/sendspin_sync/manifest.json` and `VERSION`
   in `const.py`, update `CHANGELOG.md`.
2. `make test`, then commit, tag and push: `git tag -a vX.Y.Z -m vX.Y.Z && git push origin main vX.Y.Z`.
3. Create a GitHub release for the tag with the CHANGELOG notes. HACS offers the
   release as an update; install it and restart Home Assistant once.

Without HACS, on a Home Assistant OS host with SSH access:
`HA_HOST=root@homeassistant.local scripts/release-prod.sh vX.Y.Z` copies the tag
next to the live copy, swaps it in and runs the config check (optional:
`HA_SSH_PORT`, `HA_SSH_KEY`, `HA_CONFIG_DIR`); add `--restart` for the single
restart. Do not copy files into a live `custom_components` folder by hand.
