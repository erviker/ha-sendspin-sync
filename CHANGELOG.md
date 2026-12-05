# Changelog

## 0.1.0 (unreleased)

- First version.
- Config flow with **Log in with Music Assistant**: the browser logs in on the Music Assistant login page (local user or Home Assistant provider), the integration's callback receives the session and exchanges it for a long-lived admin token, then revokes the session. Manual token entry as fallback. Reauth and reconfigure use the same login. Options flow for poll interval and the Home Assistant URL used for the test signal.
- One `number` entity per Sendspin player for the Music Assistant `sendspin_static_delay` setting (0 to 5000 ms, latency compensation: higher plays earlier). The entity is unavailable while the player is offline or does not support a delay, and a repair issue names online players without delay support.
- Services to start and stop a calibration session, solo a member and set the test volume. Every member's volume, mute and queue are saved and restored, also on idle timeout, unload and Home Assistant shutdown.
- Bundled `sendspin-sync-card` Lovelace card (English and Norwegian Bokmål): manual adjustment, solo, and a microphone measurement that proposes delays.
