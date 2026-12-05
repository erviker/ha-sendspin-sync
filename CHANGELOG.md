# Changelog

## 0.1.0 (unreleased)

- First version.
- Config flow for the Music Assistant URL and a long-lived token, with reauth, reconfigure and an options flow (poll interval, Home Assistant URL used for the test signal).
- One `number` entity per Sendspin player for the Music Assistant `sendspin_static_delay` setting (0 to 5000 ms, latency compensation: higher plays earlier). The entity is unavailable while the player is offline or does not support a delay, and a repair issue names online players without delay support.
- Services to start and stop a calibration session, solo a member and set the test volume. Every member's volume, mute and queue are saved and restored, also on idle timeout, unload and Home Assistant shutdown.
- Bundled `sendspin-sync-card` Lovelace card (English and Norwegian Bokmål): manual adjustment, solo, and a microphone measurement that proposes delays.
