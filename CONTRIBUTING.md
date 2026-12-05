# Contributing / development

Production Home Assistant is never used for development. Everything below runs
on your own machine.

## Dev loop

Requirements: Docker, Node 22+, Python 3.13+ (numpy for the signal tests).

```sh
make dev            # dev HA on http://localhost:8123 (user dev / dev-dev-dev), fake Music Assistant
make dev-restart    # after Python changes (a container restart takes seconds)
make dev-logs
make dev-down       # stop; make dev-reset also deletes .dev/
```

`make dev` starts the Home Assistant version production runs (`HA_VERSION`, default
2026.11.3) with its config in `.dev/ha-config` (gitignored) and
`custom_components/sendspin_sync` bind-mounted read-only from the repo. The first
start onboards a `dev` user, connects the integration to the fake Music Assistant
(`tests/fake_ma.py`, two sync groups, three players) and adds a "Sendspin dev"
dashboard with the card.

**Card changes need no restart:** the card is served without cache headers and its
URL carries the integration version plus a hash of the frontend files, and the card
loads `sync-math.js` with the same query. Edit, then hard-refresh the browser
(Ctrl+Shift+R). `localhost` is a secure context, so the microphone works there.

### Real Music Assistant

```sh
make dev-real       # dev HA bound to all interfaces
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

## Releases

Production only gets tagged releases, installed once, with one restart, at night
(unless the owner asks otherwise). Never copy files into a production
`custom_components` by hand.

1. Bump `version` in `custom_components/sendspin_sync/manifest.json` and `VERSION`
   in `const.py`, update `CHANGELOG.md`.
2. `make test`, then commit and tag: `git tag v0.2.0 && git push origin main v0.2.0`.
3. Install:
   - from GitHub (once published): HACS > Custom repositories > this repo, then
     update the integration in HACS and restart once;
   - until then (HACS cannot install from other git hosts):
     `HA_HOST=root@<ha-host> HA_SSH_PORT=22222 HA_SSH_KEY=<key> scripts/release-prod.sh v0.2.0`
     copies the tag next to the live copy, swaps it in and runs the config check;
     add `--restart` for the single restart, at night.
