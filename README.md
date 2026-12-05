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
- **Music Assistant 2.10.15 or newer** with the Sendspin provider (older versions
  are untested). The delay setting only exists on Music Assistant versions whose
  Sendspin provider offers `sendspin_static_delay`, and only for Sendspin clients
  that announce output-delay support. On older servers or clients the entity stays
  *unavailable* and the card says why.
- A Music Assistant **administrator** user (changing a player setting needs admin
  rights). The setup logs in and creates the token for you.
- For the microphone measurement: Home Assistant opened over **HTTPS** (or the
  Home Assistant companion app). Browsers only allow the microphone in a secure context.
- Music Assistant must be able to download the test signal from Home Assistant
  (see *Options*).

## Installation

Before you install, check the [requirements](#requirements): Home Assistant
2025.1+, **Music Assistant 2.10.15 or newer** with the Sendspin provider, and a
Music Assistant **administrator** account for the setup (the integration changes
player settings, which needs admin rights).

### HACS (custom repository)

Sendspin Sync is not in the HACS default list yet. Add it as a custom repository:

1. In Home Assistant open **HACS**, then the three dots (top right) > *Custom repositories*.
2. Repository `https://github.com/erviker/ha-sendspin-sync`, type *Integration*, *Add*.
3. Search for **Sendspin Sync** in HACS, *Download*, and restart Home Assistant.
4. Add the integration (see [Configuration](#configuration)).

Updates then show up in HACS like any other integration.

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
  the test signal (`/api/sendspin_sync/signal/noise.wav`, `chirp.wav` or `clicks.wav`, no authentication, contains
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

### Calibrate speakers (microphone)

Speakers in a sync group are often in different rooms or on different floors, so
they are measured one at a time while you walk around with the phone.

1. Pick the sync group, untick speakers you do not want to measure, press
   *Start calibration*. The card measures the background noise for 1.5 s, then a
   quiet test noise starts on the group. Only the speaker you are at is audible;
   the others are turned down to volume 0 (they keep playing silently, so all of
   them stay on one timeline).
2. For each speaker: go to it, hold the phone about **1 m in front of it** (the same
   distance for every speaker: sound needs 2.9 ms per metre) and press *Measure*.
   The card records 2 s windows until it has 4 consistent ones (or gives up after
   25 s, 50 s with *Longer measurement*) and shows the quality: good, OK or poor.
   Then *Next speaker*.
3. After the last speaker you can measure the first one again (recommended): it
   pins the drift of the phone's clock over the walk.
4. *Finish* restores every player and shows the proposed delays: the earliest
   speaker gets 0 ms, every later one as much compensation as it is late. Existing
   delays are taken into account. *Apply proposal* saves them.

Keep the screen on during the walk (the card asks for a wake lock). If the browser
suspends the recording the card stops and asks you to start again.

Every calibration is stored in Home Assistant (`.storage/sendspin_sync.measurements`).
To re-measure one speaker later, or add a new one, calibrate it together with any
one speaker that was measured before: sessions are linked through shared speakers
and solved together (least squares). Speakers that are not linked to the others are
reported and get no proposal.

#### How the measurement works

- **Test sound** (*Testlyd* in the card), all 6 minutes long and non-repeating,
  with a 1.5 s fade-in and a fade-out when the session stops:
  - *Musical* (default): soft kalimba-like notes from a pentatonic scale at random
    times and pitches, each with a short bright "tine" click for a sharp peak.
    About 9 dB quieter than *Precise*. 3 s windows, about 13 s per speaker.
  - *Soft*: rain/surf-like pink noise with the top octave rolled off and slow swells,
    about 17 dB quieter than *Precise*. 4 s windows, about 17 s per speaker.
  - *Precise*: band-limited noise 1.5–8 kHz at about -15 dBFS. Fastest (2 s windows,
    about 9 s per speaker) and the most robust, but harsh.
- **Matched filter:** in the band of the chosen sound, the recording is resampled to 16 kHz, impulsive frames
  (shouts, bangs, clatter: 10 ms frames more than 8× the window's median in-band
  energy) are cut out, and the window is cross-correlated with the reference in the
  frequency domain, limited to the signal band (zero phase, no delay bias) with
  partial (PHAT-β) whitening. The analytic envelope's peak gives the arrival time.
- **Per window:** rejected for clipping, more than 50 % gated frames, or a weak peak
  (peak-to-noise below 8, about twice what pure noise produces, or peak-to-sidelobe
  below 1.6 outside ±60 ms of echoes).
- **Per speaker:** median and MAD of the accepted windows; only windows within
  max(2.5 ms, 3σ) count, and they must be a majority. good = 4 within 1 ms MAD,
  OK = 2 within 2.5 ms, otherwise poor: *too much noise*, no proposal.
- **Across the walk:** one least-squares fit of all accepted windows with one
  latency per speaker and a common clock-drift term (phone vs server clock).
  The phone's own input latency is the same for every speaker in a session and
  cancels.

Why not play to one speaker at a time and measure absolutely? That needs the
Sendspin server timestamp at which the signal's first sample is scheduled. Music
Assistant's API only reports a player's elapsed time with about one second of
precision (`elapsed_time` / `elapsed_time_last_updated`); the exact timestamps are
only seen by Sendspin clients (MA's authenticated `/sendspin` proxy). Joining as a
Sendspin client from the browser would need the MA token in the browser and a
Sendspin client implementation. One continuous group stream gives all speakers the
same timeline instead; the others just play at volume 0. Speakers are linked
across sessions through one shared, already measured speaker.

Safety checks: if the final check of the first speaker differs more than 5 ms from
the walk's prediction (stream or recording interrupted), the drift is implausible
(at the ±300 ppm limit), the fit residual is above 3 ms, or the walk lasted longer
than the 6 minute signal without a final check, nothing is proposed. A speaker that
was poor in this session but has an earlier measurement keeps the earlier value
(marked with *). The test noise session stops by itself 3 minutes after the card
was closed.

#### Error budget (typical)

| Source | Size |
|---|---|
| Matched filter per window (simulated, idealised; down to -20 dB broadband SNR) | < 0.1 ms |
| Phone clock drift after correction (5–10 ppm residual over a 3 min walk) | ~1 ms (less with the final check) |
| Distance to the speaker (1 m ± 0.3 m) | ±0.9 ms |
| Linking a later session through a shared speaker | ~0.5 ms per link |
| **Total** | **about ±2 ms** |

Offline tests (`tests/js/noise-robustness.test.mjs`, `tests/js/walk-sim.test.mjs`)
mix the real signal, simulated room echo and babble/child speech, music, TV noise,
fan/running-water noise (full energy inside the signal band) and impulsive bursts at
+10 to -30 dB *broadband* SNR at the microphone, plus phone clock drift,
input-latency jitter and different distances. The simulation is idealised (synthetic
rooms and noise, no real microphone). Accepted estimates stay within 0.1 ms per
speaker and 1 ms end to end; when nothing usable is heard (-30 dB babble, TV or fan)
the speaker is rejected instead of getting a wrong value. The synthetic music has
little energy in the signal band, which is why it is still measured at -30 dB.

## Services

| Service | Fields | What it does |
| --- | --- | --- |
| `sendspin_sync.start_session` | `group_id`, `signal` (`noise`, `chirp`, `clicks`, `none`), `volume` | Save state, set test volume, play the signal to the group (looped) |
| `sendspin_sync.solo` | `group_id`, `player_id` (empty = all) | Turn every other member down to volume 0 (mute only as fallback) |
| `sendspin_sync.set_volume` | `group_id`, `volume` | Change the test volume |
| `sendspin_sync.stop_session` | `group_id` (optional) | Stop the signal and restore everything; returns warnings |
| `sendspin_sync.refresh` | | Re-read Music Assistant |

Only one session runs at a time. An idle session is restored automatically after
20 minutes, and on integration unload or Home Assistant shutdown.

### Upgrading Sendspin clients

Sendspin 9 derives the client id from a new key pair, so Music Assistant sees an
upgraded client as a new player. Add the new player to your sync groups in place of
the old one, remove the old player in Music Assistant, then delete the old device on
its Home Assistant device page and rename the new entities to the old entity ids if
automations refer to them.

### Restore limits

- The signal is played with repeat set to *one*, so the group never continues into your
  queue at test volume. The previous repeat mode is restored.
- A queue that was playing resumes on the same item and position.
- A paused queue comes back stopped on the same item.
- If the queue had played to its end, Music Assistant clears it when the test signal is
  enqueued. The integration rebuilds it from the saved items (position is lost).

## Test sound comparison

Same speaker volume and room noise for all sounds (the noise level is set relative to
*Precise*, so quieter sounds see a lower SNR). Simulated, idealised: accepted error /
time per speaker, or rejected.

| Sound | Noise | +10 dB | 0 dB | -10 dB | -20 dB |
|---|---|---|---|---|---|
| Precise | babble / TV / fan | 0.01 ms, 9 s | 0.01 ms, 9 s | 0.01 ms, 9 s | 0.01 ms, 9 s |
| Musical | babble | 0.00 ms, 13 s | 0.01 ms, 13 s | 0.01 ms, 32 s | rejected |
| Musical | TV | 0.00 ms, 13 s | 0.00 ms, 13 s | 0.01 ms, 23 s | rejected |
| Soft | babble | 0.00 ms, 17 s | 0.01 ms, 17 s | 0.00 ms, 26 s | rejected |
| Soft | TV | 0.00 ms, 17 s | 0.01 ms, 17 s | 0.01 ms, 34 s | rejected |

In a loud room, use *Precise*, *Longer measurement* or a higher test volume.

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md) for the dev loop (local dev Home Assistant
with a fake Music Assistant) and the release flow.

```sh
pip install -r requirements_test.txt
python -m pytest            # MA client, login/token exchange, session save/restore, models, signals (MA is mocked)
node --test "tests/js/*.test.mjs"  # delay math, noise robustness sweep, room-to-room walk simulation
python tests/ha_harness/harness.py        # inside a Home Assistant environment: config flows
                                          # (login, callback, reauth, manual), entities, services, views
```

## License

MIT
