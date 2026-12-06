# Changelog

## 0.3.3

### Security

Fixes from a security review. Update recommended.

- **Token leak through error messages:** the Music Assistant client no longer follows HTTP redirects (aiohttp would resend the `Authorization` header to the new location), treats a 3xx answer as an error, and never puts `repr()` of a transport error into a message. **If your Music Assistant URL redirects** (for example `http://` to `https://` at a proxy), the integration now reports the redirect target instead of following it: reconfigure with that address. Before, a redirect loop put the bearer token into the coordinator error log, service errors and the session restore report. Error bodies that echo the token are redacted.
- **Queue safety:** the group queue is read page by page (it was cut at 500 items, so a restore could truncate a long queue and stop playback). Restore removes only this session's test signal, by id; the queue is only cleared and rebuilt when that gives exactly the same items back, otherwise it is left alone with a warning. Changes made to the queue during a session are kept. Queues over 2000 items are never listed or rebuilt. A finished queue that could not be rebuilt exactly is not used for a test signal at all.
- **Plain HTTP warning:** the setup warns when the Music Assistant URL is `http://` to a host other than localhost or the Music Assistant add-on, and a repair issue stays open while it is. The README documents what the token can do (verified against the Music Assistant 2.10.15 source: player settings need the `config.players.write` scope, only the admin and internal service roles have it).
- **Calibration sessions** are kept alive only by the card that started them (a `keepalive_token` returned by `start_session`, sent with the new `sendspin_sync/keepalive` WebSocket command). Reading the state no longer extends a session, so a forgotten dashboard can no longer keep a test signal playing.
- `start_session`, `solo`, `set_volume`, `stop_session` and `refresh` require a Home Assistant administrator (automations and scripts may still call them).
- Removing the integration revokes the Music Assistant token if the integration created it (best effort; entries from 0.3.2 and older only when the token carries the integration's name).
- **Test signal endpoint:** without Home Assistant credentials it only serves the running session's signal, by a random per-session token in the URL. Signals are rendered block by block straight to `.cache/sendspin_sync/` on disk, once per version (a few MB of memory instead of 370-610 MB peaks) and no longer at every setup.
- A login code that reaches the callback for an unknown or expired request is revoked in Music Assistant (best effort, rate limited, only towards the configured Music Assistant).
- Tokens are named per Home Assistant instance (*Home Assistant - Sendspin Sync (xxxxxxxx)*); cleanup only revokes this instance's tokens, and the old shared name only when it is the token being replaced.
- `sendspin_sync/state`: refresh is admin only and debounced, and non-admin users get no Music Assistant error text in the restore report.
- Dev and CI: `scripts/dev.sh` binds to localhost unless `--lan`, sets a random password at every `up` and onboards before publishing the port; workflows run with `contents: read` and actions pinned to commit SHAs (Dependabot keeps them current); `release-prod.sh` validates `HA_CONFIG_DIR`, uploads to a `mktemp` dir and rolls back if `ha core check` fails; `card-e2e.sh` passes values as arguments.

### Other changes

- `numpy` is declared in the manifest (Home Assistant OS and Container already ship it).
- The test sounds are generated differently (same spectra and levels; new seed for *Soft*), so the card downloads them once more.
- Music Assistant users with the internal *service* role are accepted besides *admin*.

## 0.3.2

- New icon: two speakers whose sound meets on one shared timeline mark. The source is `assets/brand/icon.svg`, rendered with `scripts/render-icon.sh` (Home Assistant 2026.3 or later shows icons from the integration's `brand/` folder).

## 0.3.1

- Fix: a running calibration was stopped when Lovelace moved the card in the page (re-layout on rotation or column changes, common on phones). The card now only stops it if it stays detached for 15 s; a closed page is still covered by the server-side timeout.
- Fix: the manual delay slider could be changed by accident while scrolling on a phone. Manual adjustment is now collapsed by default and uses a number field (applied on enter/blur) and ±1/±10 buttons.
- Clear message when the calibration session ended on the server.
- Every calibration attempt (finished, blocked or aborted) stores per-window statistics (`.storage/sendspin_sync.attempts`, last 30; WebSocket `sendspin_sync/attempts`) for troubleshooting.

## 0.3.0

- First version.
- Config flow with **Log in with Music Assistant**: the browser logs in on the Music Assistant login page (local user or Home Assistant provider), the integration's callback receives the session and exchanges it for a long-lived admin token, then revokes the session. Manual token entry as fallback. Reauth and reconfigure use the same login. Options flow for poll interval and the Home Assistant URL used for the test signal.
- One `number` entity per Sendspin player for the Music Assistant `sendspin_static_delay` setting (0 to 5000 ms, latency compensation: higher plays earlier). The entity is unavailable while the player is offline or does not support a delay, and a repair issue names online players without delay support.
- Services to start and stop a calibration session, solo a member and set the test volume. Every member's volume, mute and queue are saved and restored, also on idle timeout, unload and Home Assistant shutdown.
- Bundled `sendspin-sync-card` Lovelace card (English and Norwegian Bokmål): manual adjustment, solo, and a microphone measurement that proposes delays.
- Solo uses volume 0 instead of mute (some Sendspin clients mute the whole system sink, mute support varies).
- Delay values are read with `config/players/get_value`; `get_entries` only returns definitions, so values always read as the default before.
- A member whose two recordings disagree is not given a proposal.
- A stopped test item that MA refuses to delete is removed by rebuilding the queue.
- Volume and mute to restore are read from the Sendspin protocol player (the universal player's cached state can lag), mute is sent before volume with a short gap, and volume is re-sent once after restore (older clients race read-modify-write updates of the sink).
- Room-to-room calibration wizard: speakers are measured one at a time while the user walks with the phone (works across floors). One continuous group stream keeps a common timeline; a least-squares fit removes phone clock drift; an optional final check of the first speaker pins it.
- Measurements are stored per player in Home Assistant and linked across sessions through shared speakers, so a single speaker can be re-measured or added later.
- Noise-robust measurement: 6 min band-limited (1.5–8 kHz) noise signal, frequency-domain matched filter with PHAT-β weighting and analytic envelope, impulse gating, clipping and confidence checks, median/MAD aggregation with good/OK/poor quality, noise floor display, longer measurement option.
- AudioWorklet recording with context frame stamps (analysis never drops samples).
- Offline test suites: noise robustness sweep and walk simulation.
- Calibration safety checks (final-check consistency, drift limit, fit residual, walk longer than the signal), widening search before the first lock, keepalive and stop when the card closes, `start_session` can start with only one member audible (`solo`), 3 minute idle timeout for the noise signal.
- Polyphase resampler (about 20x faster reference preparation on the phone).
- Devices of Sendspin players that Music Assistant no longer knows (for example after a Sendspin 9 upgrade, which changes the client identity) can be deleted from the device page.
- Pleasant test sounds: *Musical* (default, pentatonic plucks) and *Soft* (rain-like), with *Precise* noise as an option; per-sound correlation band and window length; fade-out when a session stops.
- Calibration sessions store diagnostics (fit residual, final check, noise floor, per speaker SNR and rejected windows).
- The coordinator no longer asks MA about Sendspin outputs it lists as unavailable (that only logged errors in MA).
- Card URL carries a content hash; the card loads its math module with the same version.
- Dev loop (`make dev`, fake Music Assistant), headless browser test of the wizard, release script, CONTRIBUTING.md.

