# Sendspin Sync

[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz/docs/faq/custom_repositories)
[![Validate](https://github.com/erviker/ha-sendspin-sync/actions/workflows/validate.yml/badge.svg)](https://github.com/erviker/ha-sendspin-sync/actions/workflows/validate.yml)
[![Tests](https://github.com/erviker/ha-sendspin-sync/actions/workflows/tests.yml/badge.svg)](https://github.com/erviker/ha-sendspin-sync/actions/workflows/tests.yml)

Line up the audio of Sendspin players in a
[Music Assistant](https://music-assistant.io/) sync group, from your phone.

Music Assistant keeps Sendspin players in sync on the network, but every device
still has its own output latency (sound card, Bluetooth, amplifier, speaker DSP).
Music Assistant has a per-player **static playback delay** setting
(`sendspin_static_delay`, 0 to 5000 ms) to compensate. It is latency
compensation: a **higher value makes the player play earlier** (the client
schedules audio that many milliseconds ahead). This integration makes that
setting easy to use:

- a `number` entity per Sendspin player for the delay, so you can put it on any dashboard;
- a bundled Lovelace card with manual adjustment (±1/±10 ms, slider) and a **Solo** button per player;
- a **microphone measurement** in the card: it plays a test signal to the group, records each player alone in turn and proposes delays. You review and apply them.

All volumes, mute states and the group queue are saved before a session and restored afterwards.

## Requirements

- Home Assistant 2025.1 or newer (tested on 2026.11).
- A Music Assistant server with the Sendspin provider and HTTP API tokens.
  Tested with Music Assistant **2.10.15**. The delay setting only exists on
  Music Assistant versions whose Sendspin provider offers `sendspin_static_delay`,
  and only for Sendspin clients that announce output-delay support. On older
  servers or clients the entity stays *unavailable* and the card says why.
- A Music Assistant **administrator** user (changing a player setting needs admin
  rights). The setup logs in and creates the token for you.
- For the microphone measurement: Home Assistant opened over **HTTPS** (or the
  Home Assistant companion app). Browsers only allow the microphone in a secure context.
- Music Assistant must be able to download the test signal from Home Assistant
  (see *Options*).

## Installation

### HACS (custom repository)

1. HACS > three dots > *Custom repositories*.
2. Repository `https://github.com/erviker/ha-sendspin-sync`, type *Integration*.
3. Install **Sendspin Sync** and restart Home Assistant.

### Manual

Copy `custom_components/sendspin_sync` into your Home Assistant
`config/custom_components/` folder and restart Home Assistant.

## Configuration

*Settings > Devices & services > Add integration > Sendspin Sync*

1. **Music Assistant URL**: the address Home Assistant uses to reach the server
   (pre-filled from the Music Assistant integration when present, otherwise
   `http://localhost:8095`). It only has to work from Home Assistant.
2. Choose **Log in with Music Assistant** (recommended) or **Enter a token manually**.

### Log in with Music Assistant

1. Confirm two addresses that must work in **your browser**:
   - *Music Assistant address*: defaults to the address Music Assistant reports for itself (`/info`).
   - *Home Assistant address*: where Music Assistant sends you back after the login.
     Defaults to Home Assistant's local address.
2. A window opens with the Music Assistant login page. Log in with a Music Assistant
   user, or with the *Home Assistant* button if your Music Assistant users come from
   Home Assistant.
3. Music Assistant redirects back to `/api/sendspin_sync/auth/callback`, the dialog in
   Home Assistant continues by itself and the window closes.
4. The integration exchanges the short-lived login session for a long-lived token named
   *Home Assistant - Sendspin Sync* (valid one year), revokes the login session and any
   older token with that name, and stores the token only in the config entry.

The user must be a Music Assistant **administrator**.

Music Assistant only sends the login result to addresses it trusts: private IP
addresses, `localhost`, `http(s)://homeassistant.local/` without a port, and its own
base or external URL. The default Home Assistant address is the first of these
candidates that Music Assistant trusts: the internal URL, the local IP address, the
address you are using. For any other address (for example a public HTTPS name, or
`homeassistant.local:8123`):

- the *Home Assistant* login shows a consent page before redirecting;
- the username/password login is refused (Music Assistant's login page shows
  "Network error").

Use a local Home Assistant address in step 1, or set Music Assistant's external URL, in
that case. In the companion app the login page opens in a browser window; the same
address rules apply.

When the token expires or is revoked, Home Assistant starts a reauthentication that
offers the same login.

### Manual token

Create a long-lived access token in the Music Assistant web UI from your user profile
and paste it. It is validated against the Music Assistant API.

### Options

- **Poll interval**: how often groups, players and delays are read (default 30 s).
- **Home Assistant URL for Music Assistant**: base URL Music Assistant uses to fetch
  the test signal (`/api/sendspin_sync/signal/chirp.wav` or `clicks.wav`, no authentication, contains
  only generated tones). Defaults to Home Assistant's internal URL. If Music Assistant
  runs as an add-on with host networking, `http://127.0.0.1:8123` also works.

## The card

The card is registered automatically. Add it to any dashboard:

```yaml
type: custom:sendspin-sync-card
# optional
group: syncgroup_xxxxxxxx   # pre-select a sync group (Music Assistant player id)
title: Speaker sync
```

The card follows the Home Assistant language (English and Norwegian Bokmål).

### Manual mode

1. Pick the sync group.
2. Optionally start a *listening session* with the click track (or no signal, to keep
   your own music) and use **Solo** to hear one player at a time.
3. Adjust each player's delay. Changes are saved to Music Assistant and pushed to the
   player immediately.
4. Press *Stop and restore*.

### Microphone measurement

1. Stand where you usually listen, keep the room quiet, press *Start measurement*.
2. The card plays a chirp signal to the group and records every player alone, in the
   order A B C C B A, about 3.5 s per step.
3. It cross-correlates each recording with the known signal to find when each player is
   heard, then proposes values: the earliest player gets 0 ms, every later player gets
   as much compensation as it is late. Existing values are taken into account.
   Recordings that are too quiet or ambiguous are discarded.
4. Review the table and press *Apply proposal*. Measure once more to confirm: the
   difference between first and last player should now be a few milliseconds.

Values cannot be negative, so a player that is heard too early cannot be held back;
calibration advances the late players instead. The microphone audio is processed in the
browser and never leaves the device.

A player that is a member of several sync groups has one delay for all of them. The card
warns about this.

## Services

| Service | Fields | What it does |
| --- | --- | --- |
| `sendspin_sync.start_session` | `group_id`, `signal` (`chirp`, `clicks`, `none`), `volume` | Save state, set test volume, play the signal to the group (looped) |
| `sendspin_sync.solo` | `group_id`, `player_id` (empty = all) | Turn every other member down to volume 0 (mute only as fallback) |
| `sendspin_sync.set_volume` | `group_id`, `volume` | Change the test volume |
| `sendspin_sync.stop_session` | `group_id` (optional) | Stop the signal and restore everything; returns warnings |
| `sendspin_sync.refresh` | | Re-read Music Assistant |

Only one session runs at a time. An idle session is restored automatically after
20 minutes, and on integration unload or Home Assistant shutdown.

### Restore limits

- The signal is played with repeat set to *one*, so the group never continues into your
  queue at test volume. The previous repeat mode is restored.
- A queue that was playing resumes on the same item and position.
- A paused queue comes back stopped on the same item.
- If the queue had played to its end, Music Assistant clears it when the test signal is
  enqueued. The integration rebuilds it from the saved items (position is lost).

## Development

```sh
pip install -r requirements_test.txt
python -m pytest            # MA client, login/token exchange, session save/restore, models, signals (MA is mocked)
node --test tests/js/sync-math.test.mjs   # delay math and end-to-end correlation
python tests/ha_harness/harness.py        # inside a Home Assistant environment: config flows
                                          # (login, callback, reauth, manual), entities, services, views
```

## License

MIT
