# Changelog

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

