// Sendspin Sync calibration card. Auto-loaded by the sendspin_sync integration.
// load the math module with the same ?v= (version + content hash) as this file
const {
  WORK_RATE,
  aggregate,
  bandLevelDb,
  expectedPosition,
  fitDrift,
  measureWindowAt,
  parseWav,
  prepareReference,
  proposeFromLatencies,
  rejectReason,
  solveSessions,
  unwrapArrival
} = await import(new URL(`./sync-math.js${new URL(import.meta.url).search}`, import.meta.url).href)

const STRINGS = {
  en: {
    title: 'Sendspin sync',
    not_configured: 'Sendspin Sync is not set up yet. Add the integration under Settings > Devices & services.',
    ma_error: 'Could not read from Music Assistant. Check the integration.',
    no_groups: 'No sync groups found in Music Assistant.',
    group: 'Sync group',
    shared: (name, groups) => `${name} is also in ${groups}. It has one delay for all groups, so a change here affects those groups too.`,
    manual: 'Manual adjustment',
    manual_help: 'Changes apply immediately. A higher value makes the player play earlier (it compensates for its output latency). Use Solo to hear one player at a time.',
    status_unsupported: 'This player does not support a sync delay (older Sendspin client or Music Assistant version).',
    status_offline: 'Player is offline. The delay can be changed when it is connected.',
    status_no_sendspin: 'Not a Sendspin player.',
    session: 'Listening session',
    session_help: 'Saves volume, mute and queue for every member, then restores them when you stop.',
    signal: 'Signal',
    sig_clicks: 'Click track',
    sig_noise: 'Test noise',
    sig_none: 'None (keep my music)',
    volume: 'Test volume',
    start: 'Start',
    stop: 'Stop and restore',
    solo: 'Solo',
    all: 'All',
    running_other: (g) => `A session is running for ${g}.`,
    error: 'Error',
    restore_warn: 'Restore finished with warnings:',
    // calibration wizard
    wiz: 'Calibrate speakers',
    wiz_help: 'Walk to each speaker in turn with the phone. A quiet test noise plays on one speaker at a time. Speakers on other floors are fine.',
    wiz_pick: 'Speakers to measure',
    wiz_hist: (d) => `measured ${d}`,
    wiz_need_two: 'Pick at least two speakers. To re-measure one speaker, also pick one that was measured before.',
    wiz_long: 'Longer measurement (noisy rooms)',
    wiz_sound: 'Test sound',
    session_gone: 'The calibration session ended on the server (closed in another window or timed out). Start again.',
    snd_musical: 'Musical (soft notes)',
    snd_soft: 'Soft (like rain)',
    snd_noise: 'Precise (noise, fastest)',
    wiz_start: 'Start calibration',
    wiz_insecure: 'The microphone needs a secure connection. Open Home Assistant over HTTPS (or the companion app) to measure.',
    wiz_no_mic: 'This browser does not give access to the microphone.',
    wiz_loading: 'Loading test signal…',
    wiz_floor: 'Measuring background noise, keep quiet…',
    wiz_starting: 'Starting test signal…',
    wiz_floor_value: (db) => `Background noise: ${db} dB`,
    wiz_go: (name, i, n) => `Speaker ${i} of ${n}: ${name}`,
    wiz_go_help: 'Go to this speaker and hold the phone about 1 m in front of it, at the same distance for every speaker. Keep the screen on.',
    wiz_measure: 'Measure',
    wiz_measuring: (k, n) => `Measuring… ${k} good recordings of ${n}`,
    wiz_remeasure: 'Measure again',
    wiz_next: 'Next speaker',
    wiz_check_first: (name) => `Check ${name} again (recommended)`,
    wiz_finish: 'Finish',
    wiz_cancel: 'Cancel',
    wiz_snr: (db) => `signal ${db} dB above noise`,
    q_good: 'Good',
    q_ok: 'OK',
    q_poor: 'Poor',
    too_noisy: 'Too much noise or the speaker was not heard. Move closer to the speaker or wait for a quieter moment, then measure again.',
    rej_clipping: 'too loud (clipping)',
    rej_impulsive: 'noise bursts',
    rej_low_confidence: 'not clearly heard',
    broken: 'The recording was interrupted (screen locked or app in the background). Start again.',
    summary: 'Result',
    col_player: 'Speaker',
    col_quality: 'Quality',
    col_now: 'Now',
    col_new: 'Proposed',
    drift: (ppm) => `Phone clock drift ${ppm} ppm (corrected).`,
    not_linked: (names) => `Not linked to the other speakers: ${names}. Measure them together with at least one of the others.`,
    apply: 'Apply proposal',
    applied: 'Delays saved.',
    cannot_adjust: (name) => `${name} is late but has no adjustable delay.`,
    saved: 'Measurements saved. A single speaker can be re-measured later together with any one measured speaker.',
    blocked_check: (ms) => `The check of the first speaker differs by ${ms} ms from the start of the walk. The stream or the recording was probably interrupted, so nothing is proposed. Measure again.`,
    from_history: '* from an earlier measurement',
    blocked_drift: 'The phone clock drift is implausible, so nothing is proposed. Measure again.',
    blocked_long: 'The walk took longer than the test signal and the first speaker was not checked again, so nothing is proposed. Measure again, a bit faster, or check the first speaker at the end.',
    blocked_fit: (ms) => `The measurements do not fit together (${ms} ms residual), so nothing is proposed. Measure again.`
  },
  nb: {
    title: 'Lydsynk',
    not_configured: 'Sendspin Sync er ikke satt opp ennå. Legg til integrasjonen under Innstillinger > Enheter og tjenester.',
    ma_error: 'Fikk ikke lest fra Music Assistant. Sjekk integrasjonen.',
    no_groups: 'Fant ingen synkgrupper i Music Assistant.',
    group: 'Synkgruppe',
    shared: (name, groups) => `${name} er også med i ${groups}. Den har én forsinkelse for alle grupper, så en endring her påvirker også disse.`,
    manual: 'Manuell justering',
    manual_help: 'Endringer gjelder med en gang. Høyere verdi gjør at spilleren spiller tidligere (kompenserer for forsinkelsen i utgangen). Bruk Solo for å høre én spiller om gangen.',
    status_unsupported: 'Denne spilleren støtter ikke synkforsinkelse (eldre Sendspin-klient eller Music Assistant-versjon).',
    status_offline: 'Spilleren er frakoblet. Forsinkelsen kan endres når den er tilkoblet.',
    status_no_sendspin: 'Ikke en Sendspin-spiller.',
    session: 'Lytteøkt',
    session_help: 'Lagrer volum, demping og kø for alle medlemmer og gjenoppretter dem når du avslutter.',
    signal: 'Signal',
    sig_clicks: 'Klikkespor',
    sig_noise: 'Teststøy',
    sig_none: 'Ingen (behold musikken min)',
    volume: 'Testvolum',
    start: 'Start',
    stop: 'Avslutt og gjenopprett',
    solo: 'Solo',
    all: 'Alle',
    running_other: (g) => `En økt kjører for ${g}.`,
    error: 'Feil',
    restore_warn: 'Gjenopprettingen ga advarsler:',
    wiz: 'Kalibrer høyttalere',
    wiz_help: 'Gå til høyttalerne én etter én med telefonen. En svak teststøy spilles på én høyttaler om gangen. Høyttalere i andre etasjer går fint.',
    wiz_pick: 'Høyttalere som skal måles',
    wiz_hist: (d) => `målt ${d}`,
    wiz_need_two: 'Velg minst to høyttalere. For å måle én høyttaler på nytt, velg også én som er målt før.',
    wiz_long: 'Lengre måling (støyende rom)',
    wiz_sound: 'Testlyd',
    session_gone: 'Kalibreringsøkten ble avsluttet på serveren (lukket i et annet vindu eller tidsavbrudd). Start på nytt.',
    snd_musical: 'Musikalsk (myke toner)',
    snd_soft: 'Myk (som regn)',
    snd_noise: 'Presis (støy, raskest)',
    wiz_start: 'Start kalibrering',
    wiz_insecure: 'Mikrofonen krever sikker tilkobling. Åpne Home Assistant over HTTPS (eller i appen) for å måle.',
    wiz_no_mic: 'Denne nettleseren gir ikke tilgang til mikrofonen.',
    wiz_loading: 'Henter testsignal…',
    wiz_floor: 'Måler bakgrunnsstøy, vær stille…',
    wiz_starting: 'Starter testsignal…',
    wiz_floor_value: (db) => `Bakgrunnsstøy: ${db} dB`,
    wiz_go: (name, i, n) => `Høyttaler ${i} av ${n}: ${name}`,
    wiz_go_help: 'Gå til denne høyttaleren og hold telefonen omtrent 1 m foran den, like langt unna for alle høyttalerne. Hold skjermen på.',
    wiz_measure: 'Mål',
    wiz_measuring: (k, n) => `Måler… ${k} gode opptak av ${n}`,
    wiz_remeasure: 'Mål på nytt',
    wiz_next: 'Neste høyttaler',
    wiz_check_first: (name) => `Kontroller ${name} igjen (anbefalt)`,
    wiz_finish: 'Ferdig',
    wiz_cancel: 'Avbryt',
    wiz_snr: (db) => `signalet ${db} dB over støyen`,
    q_good: 'God',
    q_ok: 'OK',
    q_poor: 'Dårlig',
    too_noisy: 'For mye støy, eller høyttaleren ble ikke hørt. Gå nærmere høyttaleren eller vent til det er roligere, og mål på nytt.',
    rej_clipping: 'for høyt (klipping)',
    rej_impulsive: 'støyutbrudd',
    rej_low_confidence: 'ikke tydelig hørt',
    broken: 'Opptaket ble avbrutt (skjermen låst eller appen i bakgrunnen). Start på nytt.',
    summary: 'Resultat',
    col_player: 'Høyttaler',
    col_quality: 'Kvalitet',
    col_now: 'Nå',
    col_new: 'Forslag',
    drift: (ppm) => `Klokkeavvik i telefonen ${ppm} ppm (korrigert).`,
    not_linked: (names) => `Ikke koblet til de andre høyttalerne: ${names}. Mål dem sammen med minst én av de andre.`,
    apply: 'Bruk forslag',
    applied: 'Forsinkelsene er lagret.',
    cannot_adjust: (name) => `${name} kommer for sent, men har ingen justerbar forsinkelse.`,
    saved: 'Målingene er lagret. Én høyttaler kan måles på nytt senere sammen med en hvilken som helst målt høyttaler.',
    blocked_check: (ms) => `Kontrollen av første høyttaler avviker ${ms} ms fra starten av runden. Strømmen eller opptaket ble trolig avbrutt, så det gis ikke noe forslag. Mål på nytt.`,
    from_history: '* fra en tidligere måling',
    blocked_drift: 'Klokkeavviket i telefonen er urimelig, så det gis ikke noe forslag. Mål på nytt.',
    blocked_long: 'Runden tok lengre tid enn testsignalet, og første høyttaler ble ikke kontrollert på nytt, så det gis ikke noe forslag. Mål på nytt litt raskere, eller kontroller første høyttaler til slutt.',
    blocked_fit: (ms) => `Målingene passer ikke sammen (${ms} ms avvik), så det gis ikke noe forslag. Mål på nytt.`
  }
}

const SETTLE_SEC = 1.0
const TARGET_WINDOWS = 4
// seconds per speaker before giving up (doubled with "longer measurement")
const SPEAKER_TIMEOUT_SEC = { noise: 25, musical: 40, soft: 45 }

const esc = (s) =>
  String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c])
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

// AudioWorklet recorder: runs on the audio thread, so analysis on the main
// thread never drops samples. Every chunk carries its context frame number.
const WORKLET = `
class SssRecorder extends AudioWorkletProcessor {
  constructor() { super(); this.buf = new Float32Array(4096); this.n = 0; this.start = 0 }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0]
    if (!ch) return true
    if (this.n === 0) this.start = currentFrame
    this.buf.set(ch, this.n)
    this.n += ch.length
    if (this.n + 128 > this.buf.length) {
      this.port.postMessage({ frame: this.start, data: this.buf.slice(0, this.n) })
      this.n = 0
    }
    return true
  }
}
registerProcessor('sss-recorder', SssRecorder)
`

class Recorder {
  async start() {
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false, channelCount: 1 }
    })
    this.ctx = new (window.AudioContext || window.webkitAudioContext)()
    await this.ctx.resume()
    this.rate = this.ctx.sampleRate
    this.chunks = []
    this.lastFrame = 0
    const source = this.ctx.createMediaStreamSource(this.stream)
    const sink = this.ctx.createGain()
    sink.gain.value = 0
    if (this.ctx.audioWorklet) {
      const url = URL.createObjectURL(new Blob([WORKLET], { type: 'application/javascript' }))
      await this.ctx.audioWorklet.addModule(url)
      this.node = new AudioWorkletNode(this.ctx, 'sss-recorder')
      this.node.port.onmessage = (e) => this._push(e.data.frame, e.data.data)
    } else {
      this.node = this.ctx.createScriptProcessor(4096, 1, 1)
      this.node.onaudioprocess = (e) =>
        this._push(Math.round(e.playbackTime * this.rate), new Float32Array(e.inputBuffer.getChannelData(0)))
    }
    source.connect(this.node)
    this.node.connect(sink)
    sink.connect(this.ctx.destination)
    this.t0Perf = performance.now()
    this.t0Ctx = this.ctx.currentTime
  }

  _push(frame, data) {
    this.chunks.push({ frame, data })
    this.lastFrame = frame + data.length
    const keep = frame - 40 * this.rate
    while (this.chunks.length && this.chunks[0].frame + this.chunks[0].data.length < keep) this.chunks.shift()
  }

  now() {
    return this.ctx.currentTime
  }

  /** The audio clock must keep pace with the wall clock; a suspended context breaks the timeline. */
  continuous() {
    const wall = (performance.now() - this.t0Perf) / 1000
    const audio = this.ctx.currentTime - this.t0Ctx
    return Math.abs(wall - audio) < 0.5 && this.ctx.state === 'running'
  }

  async segment(startSec, lengthSec) {
    const start = Math.round(startSec * this.rate)
    const len = Math.round(lengthSec * this.rate)
    while (this.lastFrame < start + len) await sleep(50)
    const out = new Float32Array(len)
    for (const c of this.chunks) {
      const a = Math.max(start, c.frame)
      const b = Math.min(start + len, c.frame + c.data.length)
      if (b > a) out.set(c.data.subarray(a - c.frame, b - c.frame), a - start)
    }
    return out
  }

  async stop() {
    this.stream?.getTracks().forEach((t) => t.stop())
    try {
      await this.ctx?.close()
    } catch (_) {}
  }
}

class SendspinSyncCard extends HTMLElement {
  constructor() {
    super()
    this.attachShadow({ mode: 'open' })
    this._data = null
    this._group = null
    this._signal = 'clicks'
    this._volume = 30
    this._pending = {}
    this._timers = {}
    this._busy = false
    this._message = null
    this._interacting = false
    this._wiz = null
    this._history = []
    this._picked = null
    this._long = false
    this._sound = null
  }

  setConfig(config) {
    this._config = config || {}
    if (this._config.group) this._group = this._config.group
  }

  static getStubConfig() {
    return {}
  }

  getCardSize() {
    return 8
  }

  set hass(hass) {
    const first = !this._hass
    this._hass = hass
    if (first) {
      this._lang = /^(nb|no|nn)/.test(hass.language || '') ? 'nb' : 'en'
      this._refresh(true)
      this._loadHistory()
    }
  }

  connectedCallback() {
    clearInterval(this._poll)
    clearTimeout(this._detachTimer)
    this._poll = setInterval(() => {
      if (document.hidden) return
      // a session this card started from the manual controls: keep it alive
      // while the card is visible (passive state reads never do)
      if (this._own && !this._wiz) this._keepalive(this._own)
      if (!this._busy && !this._wiz) this._refresh(false)
    }, 10000)
  }

  disconnectedCallback() {
    clearInterval(this._poll)
    // Lovelace moves card elements in the DOM when it re-lays out a view
    // (rotation, column changes). Only stop a running calibration if the card
    // stays detached; a closed page is also covered by the server-side
    // keepalive timeout.
    if (this._wiz) {
      clearTimeout(this._detachTimer)
      this._detachTimer = setTimeout(() => {
        if (!this.isConnected && this._wiz) this._wizAbort(null, 'detached')
      }, 15000)
    }
  }

  t(key, ...args) {
    const v = STRINGS[this._lang || 'en'][key] ?? STRINGS.en[key]
    return typeof v === 'function' ? v(...args) : v
  }

  async _refresh(force) {
    if (!this._hass) return
    try {
      // only administrators may make the server re-read Music Assistant
      const refresh = !!force && !!this._hass.user?.is_admin
      this._data = await this._hass.callWS({ type: 'sendspin_sync/state', refresh })
      this._error = null
    } catch (err) {
      this._error = err.message || String(err)
    }
    const groups = this._data?.groups || []
    if (this._own && this._data && this._data.session?.group_id !== this._own.group_id) this._own = null
    if (this._data?.session) this._group = this._data.session.group_id
    if (!groups.find((g) => g.group_id === this._group)) this._group = groups[0]?.group_id || null
    if (!this._interacting) this._render()
  }

  async _loadHistory() {
    try {
      this._history = (await this._hass.callWS({ type: 'sendspin_sync/measurements' })).sessions || []
    } catch (_) {
      this._history = []
    }
  }

  _groupData() {
    return (this._data?.groups || []).find((g) => g.group_id === this._group)
  }

  _measurable(group) {
    return (group?.members || []).filter((m) => m.sendspin && m.available)
  }

  _delayOf(m) {
    if (this._pending[m.entity_id] !== undefined) return this._pending[m.entity_id]
    const st = m.entity_id && this._hass.states[m.entity_id]
    if (st && !isNaN(parseFloat(st.state))) return Math.round(parseFloat(st.state))
    return m.delay_ms ?? 0
  }

  _setDelay(m, value) {
    const v = Math.max(0, Math.min(5000, Math.round(value)))
    this._pending[m.entity_id] = v
    const row = this.shadowRoot.querySelector(`[data-row="${CSS.escape(m.player_id)}"]`)
    if (row) {
      row.querySelector('.value').textContent = `${v} ms`
      const input = row.querySelector('input[type=number]')
      if (input && this.shadowRoot.activeElement !== input) input.value = String(v)
    }
    clearTimeout(this._timers[m.entity_id])
    this._timers[m.entity_id] = setTimeout(async () => {
      try {
        await this._hass.callService('number', 'set_value', { entity_id: m.entity_id, value: v })
      } catch (err) {
        this._message = `${this.t('error')}: ${err.message || err}`
        this._render()
      } finally {
        delete this._pending[m.entity_id]
      }
    }, 400)
  }

  async _call(service, data) {
    try {
      await this._hass.callService('sendspin_sync', service, data)
      this._message = null
    } catch (err) {
      this._message = `${this.t('error')}: ${err.message || err}`
    }
    await this._refresh(false)
  }

  /** Start a session; returns the keepalive handle only its starter gets. */
  async _startSession(data) {
    const resp = await this._hass.callWS({
      type: 'call_service',
      domain: 'sendspin_sync',
      service: 'start_session',
      service_data: data,
      return_response: true
    })
    const token = resp?.response?.keepalive_token
    return token ? { group_id: data.group_id, token } : null
  }

  _keepalive(own) {
    return this._hass.callWS({ type: 'sendspin_sync/keepalive', token: own.token }).catch(() => ({ alive: false }))
  }

  async _stopSession(groupId) {
    const resp = await this._hass.callWS({
      type: 'call_service',
      domain: 'sendspin_sync',
      service: 'stop_session',
      service_data: { group_id: groupId },
      return_response: true
    })
    return resp?.response
  }

  // ---------------------------------------------------------- calibration

  _lastMeasured(targetId) {
    let ts = null
    for (const s of this._history) for (const r of s.results) if (r.target_id === targetId && (!ts || s.ts > ts)) ts = s.ts
    return ts
  }

  async _wizStart() {
    const group = this._groupData()
    if (!group || this._wiz) return
    if (!window.isSecureContext) return this._flash(this.t('wiz_insecure'))
    if (!navigator.mediaDevices?.getUserMedia) return this._flash(this.t('wiz_no_mic'))
    const picked = this._measurable(group).filter((m) => this._picked?.has(m.player_id) ?? true)
    if (picked.length < 2) return this._flash(this.t('wiz_need_two'))
    const sound = this._sound || this._data.default_signal || 'musical'
    const info = this._data.signals?.[sound]
    if (!info) return this._flash(`${this.t('error')}: no signal ${sound}`)
    const wiz = (this._wiz = {
      signal: sound,
      log: [],
      band: info.band,
      windowSec: info.window,
      group,
      speakers: picked,
      idx: 0,
      phase: 'prepare',
      status: this.t('wiz_loading'),
      windows: [],
      per: {},
      anchor: null,
      wakeLock: null
    })
    this._busy = true
    this._render()
    try {
      // the signal view only serves authenticated users (and MA with the session token)
      const resp = await this._hass.fetchWithAuth(info.url, { cache: 'force-cache' })
      if (!resp.ok) throw new Error(`signal HTTP ${resp.status}`)
      const wav = parseWav(await resp.arrayBuffer())
      wiz.periodMs = (wav.samples.length / wav.sampleRate) * 1000
      wiz.refWork = prepareReference(wav)
      wiz.rec = new Recorder()
      await wiz.rec.start()
      try {
        wiz.wakeLock = await navigator.wakeLock?.request('screen')
      } catch (_) {}
      wiz.status = this.t('wiz_floor')
      this._render()
      await sleep(300)
      const t = wiz.rec.now()
      wiz.floorDb = bandLevelDb(await wiz.rec.segment(t, 1.5), wiz.rec.rate, wiz.band)
      wiz.status = this.t('wiz_starting')
      this._render()
      // every member stays in the stream (one timeline); all but one are turned down
      const own = await this._startSession({
        group_id: group.group_id,
        signal: sound,
        volume: this._volume,
        solo: picked[0].player_id
      })
      wiz.sessionStarted = true
      wiz.streamGuessSec = wiz.rec.now() + 1.0
      // keep the server-side session alive only while this card is open
      if (own) wiz.keepalive = setInterval(() => this._keepalive(own), 20000)
      wiz.onHide = () => this._wizAbort(null)
      window.addEventListener('pagehide', wiz.onHide)
      wiz.phase = 'go'
      wiz.status = null
    } catch (err) {
      await this._wizAbort(`${this.t('error')}: ${err.message || err}`)
      return
    } finally {
      this._busy = false
    }
    this._render()
  }

  _flash(msg) {
    this._message = msg
    this._render()
  }

  _expectedArrival(m) {
    const wiz = this._wiz
    // before the first lock: widen the search after misses (slow stream start)
    if (!wiz.anchor) return { ms: wiz.streamGuessSec * 1000 + 4000, half: [8, 16, 28][Math.min(2, wiz.misses || 0)] }
    // a speaker with more compensation is heard earlier
    return { ms: wiz.anchor.ms + (wiz.anchor.delay - this._delayOf(m)), half: 1.5 }
  }

  async _wizMeasure(again = false) {
    const wiz = this._wiz
    if (!wiz || wiz.phase === 'measuring') return
    const m = wiz.speakers[wiz.idx]
    // the final check of the first speaker is kept apart: it is offset by
    // the clock drift over the walk, which is exactly what it measures
    const per = wiz.checking
      ? (wiz.check ||= { windows: [], rejected: {} })
      : (wiz.per[m.player_id] ||= { windows: [], rejected: {} })
    if (again) {
      per.windows = []
      per.rejected = {}
    }
    wiz.phase = 'measuring'
    this._render()
    try {
      await this._hass.callService('sendspin_sync', 'solo', { group_id: wiz.group.group_id, player_id: m.player_id })
      let t = wiz.rec.now() + SETTLE_SEC
      const deadline = wiz.rec.now() + (SPEAKER_TIMEOUT_SEC[wiz.signal] ?? 40) * (this._long ? 2 : 1)
      const delay = this._delayOf(m)
      while (wiz.rec.now() < deadline) {
        if (!wiz.rec.continuous()) throw new Error(this.t('broken'))
        const segment = await wiz.rec.segment(t, wiz.windowSec)
        const guess = this._expectedArrival(m)
        const periodSamples = wiz.refWork.length
        const res = measureWindowAt(
          wiz.refWork, segment, wiz.rec.rate, t,
          expectedPosition(t, guess.ms, periodSamples), guess.half * WORK_RATE, wiz.band
        )
        const reason = rejectReason(res)
        per.lastSnr = Math.round(res.bandDb - wiz.floorDb)
        wiz.log.push({
          speaker: m.name, check: !!wiz.checking, t: +t.toFixed(2), arrival_ms: +res.arrivalMs.toFixed(2),
          pnr: +res.pnr.toFixed(1), psr: +res.psr.toFixed(2), snr_db: per.lastSnr,
          gated: +res.gatedFraction.toFixed(2), clip: +res.clipFraction.toFixed(4), reason
        })
        if (reason) {
          per.rejected[reason] = (per.rejected[reason] || 0) + 1
          if (!wiz.anchor) wiz.misses = (wiz.misses || 0) + 1
        } else {
          const arrivalMs = unwrapArrival(res.arrivalMs, guess.ms, wiz.periodMs)
          per.windows.push({ id: m.player_id, tSec: t, arrivalMs })
          wiz.firstT ??= t
          wiz.lastT = t
          wiz.anchor = { ms: arrivalMs, delay }
        }
        per.delay = delay
        per.agg = aggregate(per.windows.map((w) => w.arrivalMs))
        this._render()
        if (per.agg.n >= TARGET_WINDOWS && per.agg.quality === 'good') break
        t += wiz.windowSec + 0.1
        await sleep(0)
      }
    } catch (err) {
      const msg = err.message || String(err)
      await this._wizAbort(/No calibration session/.test(msg) ? this.t('session_gone') : msg, msg)
      return
    }
    wiz.phase = 'measured'
    if (wiz.checking) wiz.checkDone = true
    this._render()
  }

  async _wizNext() {
    const wiz = this._wiz
    if (!wiz) return
    if (wiz.idx < wiz.speakers.length - 1) {
      wiz.idx++
      wiz.phase = 'go'
      await this._hass.callService('sendspin_sync', 'solo', {
        group_id: wiz.group.group_id,
        player_id: wiz.speakers[wiz.idx].player_id
      })
    }
    this._render()
  }

  async _wizCheckFirst() {
    const wiz = this._wiz
    wiz.idx = 0
    wiz.checking = true
    wiz.phase = 'go'
    await this._hass.callService('sendspin_sync', 'solo', { group_id: wiz.group.group_id, player_id: wiz.speakers[0].player_id })
    this._render()
  }

  async _wizFinish() {
    const wiz = this._wiz
    if (!wiz) return
    this._busy = true
    const report = await this._wizStop()
    // inliers of every usable speaker, then one drift fit over the whole walk
    const kept = []
    const quality = {}
    for (const m of wiz.speakers) {
      const per = wiz.per[m.player_id]
      const agg = per ? aggregate(per.windows.map((w) => w.arrivalMs)) : { quality: 'poor' }
      quality[m.player_id] = agg.quality
      if (agg.quality === 'poor') continue
      const tol = Math.max(2.5, 3 * 1.4826 * (agg.mad ?? 0)) + 1
      kept.push(...per.windows.filter((w) => Math.abs(w.arrivalMs - agg.estimateMs) <= tol))
    }
    let fit = fitDrift(kept)
    const first = wiz.speakers[0].player_id
    let blocked = null
    let checked = false
    if (wiz.check?.windows.length && fit.latencyMs[first] !== undefined) {
      // the first speaker again at the end: first validate it against the
      // prediction from the walk, then use the long baseline to pin the drift
      const detrended = wiz.check.windows.map((w) => w.arrivalMs - (fit.ratePpm / 1000) * w.tSec)
      const agg = aggregate(detrended)
      if (agg.quality !== 'poor') {
        const diff = Math.abs(agg.estimateMs - fit.latencyMs[first])
        wiz.checkDiffMs = diff
        if (diff > 5) {
          blocked = this.t('blocked_check', diff.toFixed(0))
        } else {
          const tol = Math.max(2.5, 3 * 1.4826 * (agg.mad ?? 0)) + 1
          const back = wiz.check.windows.filter((w, i) => Math.abs(detrended[i] - agg.estimateMs) <= tol)
          fit = fitDrift([...kept, ...back.map((w) => ({ ...w, id: first }))])
          checked = true
        }
      }
    }
    if (!blocked && Math.abs(fit.ratePpm) >= 299) blocked = this.t('blocked_drift')
    if (!blocked && fit.residualMs > 3) blocked = this.t('blocked_fit', fit.residualMs.toFixed(1))
    if (!blocked && !checked && wiz.lastT - wiz.firstT > wiz.periodMs / 1000 - 5) blocked = this.t('blocked_long')
    const results = wiz.speakers
      .filter((m) => fit.latencyMs[m.player_id] !== undefined)
      .map((m) => ({
        target_id: m.target_id,
        player_id: m.player_id,
        name: m.name,
        intrinsic_ms: fit.latencyMs[m.player_id] + (wiz.per[m.player_id]?.delay ?? 0),
        quality: quality[m.player_id],
        n: wiz.per[m.player_id]?.agg?.n ?? 0,
        mad: wiz.per[m.player_id]?.agg?.mad ?? null,
        delay_ms: wiz.per[m.player_id]?.delay ?? null,
        snr_db: wiz.per[m.player_id]?.lastSnr ?? null,
        rejected: wiz.per[m.player_id]?.rejected ?? {}
      }))
    if (results.length >= 2 && !blocked) {
      const session = {
        id: `s${Date.now()}`,
        ts: Date.now() / 1000,
        group_id: wiz.group.group_id,
        drift_ppm: fit.ratePpm,
        residual_ms: fit.residualMs,
        checked,
        check_diff_ms: wiz.checkDiffMs ?? null,
        floor_db: wiz.floorDb ?? null,
        signal: wiz.signal ?? 'noise',
        results
      }
      try {
        await this._hass.callWS({ type: 'sendspin_sync/save_measurement', session })
      } catch (err) {
        this._message = `${this.t('error')}: ${err.message || err}`
      }
      await this._loadHistory()
    }
    const solved = solveSessions(this._history)
    const ids = wiz.group.members.filter((m) => m.sendspin).map((m) => m.target_id)
    const comp = {}
    for (const id of ids) if (solved.component[id] !== undefined) comp[solved.component[id]] = (comp[solved.component[id]] || 0) + 1
    const main = Object.entries(comp).sort((a, b) => b[1] - a[1])[0]?.[0]
    const linked = ids.filter((id) => String(solved.component[id]) === main)
    const proposal = blocked ? {} : proposeFromLatencies(solved.latencyMs, linked)
    this._logAttempt(wiz, {
      outcome: blocked ? 'blocked' : 'finished',
      reason: blocked,
      drift_ppm: fit.ratePpm,
      residual_ms: fit.residualMs,
      checked,
      check_diff_ms: wiz.checkDiffMs ?? null,
      quality,
      proposal
    })
    this._summary = {
      blocked,
      group: wiz.group,
      quality,
      proposal,
      driftPpm: fit.ratePpm,
      notLinked: wiz.group.members.filter((m) => m.sendspin && !linked.includes(m.target_id)).map((m) => m.name),
      warnings: report?.warnings || []
    }
    this._wiz = null
    this._busy = false
    await this._refresh(true)
  }

  async _wizStop() {
    const wiz = this._wiz
    let report = null
    if (wiz?.sessionStarted) {
      try {
        report = await this._stopSession(wiz.group.group_id)
      } catch (_) {}
      wiz.sessionStarted = false
    }
    clearInterval(wiz?.keepalive)
    if (wiz?.onHide) window.removeEventListener('pagehide', wiz.onHide)
    await wiz?.rec?.stop()
    try {
      await wiz?.wakeLock?.release()
    } catch (_) {}
    return report
  }

  async _wizAbort(message, reason = null) {
    const wiz = this._wiz
    await this._wizStop()
    if (wiz) this._logAttempt(wiz, { outcome: 'aborted', reason: reason || message || 'cancelled' })
    this._wiz = null
    this._busy = false
    this._message = message
    await this._refresh(true)
  }

  /** Store what happened in this calibration (per-window statistics) for troubleshooting. */
  _logAttempt(wiz, extra) {
    if (!wiz?.log) return
    const attempt = {
      ts: Date.now() / 1000,
      version: new URL(import.meta.url).search,
      signal: wiz.signal,
      group_id: wiz.group?.group_id,
      volume: this._volume,
      floor_db: wiz.floorDb ?? null,
      user_agent: navigator.userAgent.slice(0, 160),
      windows: wiz.log.slice(-300),
      ...extra
    }
    this._hass.callWS({ type: 'sendspin_sync/log_attempt', attempt }).catch(() => {})
  }

  async _applySummary() {
    const s = this._summary
    if (!s) return
    for (const m of s.group.members) {
      const v = s.proposal[m.target_id]
      if (v === undefined || !m.entity_id || !m.delay_supported || v === this._delayOf(m)) continue
      await this._hass.callService('number', 'set_value', { entity_id: m.entity_id, value: v })
    }
    this._summary = null
    this._message = this.t('applied')
    await this._refresh(true)
  }

  // ---------------------------------------------------------- rendering

  _render() {
    const d = this._data
    const root = this.shadowRoot
    let body = ''
    if (this._error) body = `<p class="warn">${esc(this._error)}</p>`
    else if (!d) body = '<p>…</p>'
    else if (!d.configured) body = `<p class="warn">${esc(this.t('not_configured'))}</p>`
    else if (!d.groups.length) body = `<p>${esc(d.last_update_success === false ? this.t('ma_error') : this.t('no_groups'))}</p>`
    else body = this._renderBody(d)
    root.innerHTML = `<style>${STYLE}</style><ha-card header="${esc(this._config?.title || this.t('title'))}"><div class="card-content">${body}</div></ha-card>`
    this._bind()
  }

  _renderBody(d) {
    const group = this._groupData()
    const session = d.session
    const opts = d.groups
      .map((g) => `<option value="${esc(g.group_id)}" ${g.group_id === this._group ? 'selected' : ''}>${esc(g.name)}</option>`)
      .join('')
    const shared = (group?.members || [])
      .filter((m) => m.other_groups?.length)
      .map((m) => `<p class="info">${esc(this.t('shared', m.name, m.other_groups.join(', ')))}</p>`)
      .join('')
    return `
      <label class="block">${esc(this.t('group'))}
        <select data-act="group" ${this._busy || session || this._wiz ? 'disabled' : ''}>${opts}</select></label>
      ${shared}
      ${this._message ? `<p class="info">${esc(this._message)}</p>` : ''}
      ${this._renderWizard(group, session)}
      ${this._wiz ? '' : this._renderManual(group, session)}`
  }

  _renderManual(group, session) {
    const sessionHere = session && session.group_id === group?.group_id
    const rows = (group?.members || []).map((m) => this._renderMember(m, sessionHere, session)).join('')
    const sessionBlock = sessionHere
      ? `<div class="row">
           <label>${esc(this.t('volume'))} <input type="range" min="0" max="100" value="${session.volume ?? this._volume}" data-act="volume"></label>
           <button data-act="solo-all" class="${session.solo ? '' : 'on'}">${esc(this.t('all'))}</button>
           <button data-act="stop" class="primary">${esc(this.t('stop'))}</button>
         </div>`
      : session
        ? `<p class="info">${esc(this.t('running_other', session.group_name))}</p>`
        : `<div class="row">
             <label>${esc(this.t('signal'))}
               <select data-act="signal">
                 ${['clicks', 'noise', 'none'].map((s) => `<option value="${s}" ${s === this._signal ? 'selected' : ''}>${esc(this.t('sig_' + s))}</option>`).join('')}
               </select></label>
             <label>${esc(this.t('volume'))} <input type="range" min="0" max="100" value="${this._volume}" data-act="volume-pre"></label>
             <button data-act="start" class="primary" ${this._busy ? 'disabled' : ''}>${esc(this.t('start'))}</button>
           </div>`
    return `
      <details ${this._manualOpen ? 'open' : ''} data-act="manual-toggle">
        <summary><h3>${esc(this.t('manual'))}</h3></summary>
        <p class="help">${esc(this.t('manual_help'))}</p>
        ${rows}
      </details>
      <h3>${esc(this.t('session'))}</h3>
      <p class="help">${esc(this.t('session_help'))}</p>
      ${sessionBlock}`
  }

  _renderMember(m, sessionHere, session) {
    if (!m.sendspin) return `<div class="member"><b>${esc(m.name)}</b><p class="help">${esc(this.t('status_no_sendspin'))}</p></div>`
    const soloBtn = sessionHere
      ? `<button data-act="solo" data-id="${esc(m.player_id)}" class="${session.solo === m.player_id ? 'on' : ''}">${esc(this.t('solo'))}</button>`
      : ''
    if (!m.delay_supported || !m.entity_id) {
      const why = m.delay_status === 'offline' ? this.t('status_offline') : this.t('status_unsupported')
      return `<div class="member" data-row="${esc(m.player_id)}"><div class="head"><b>${esc(m.name)}</b>${soloBtn}</div><p class="help">${esc(why)}</p></div>`
    }
    const v = this._delayOf(m)
    return `<div class="member" data-row="${esc(m.player_id)}">
      <div class="head"><b>${esc(m.name)}</b><span class="value">${v} ms</span>${soloBtn}</div>
      <div class="row">
        ${[-10, -1, 1, 10].map((s) => `<button data-act="step" data-id="${esc(m.player_id)}" data-step="${s}">${s > 0 ? '+' : ''}${s}</button>`).join('')}
        <input type="number" inputmode="numeric" min="0" max="5000" step="1" value="${v}" data-act="delay-input" data-id="${esc(m.player_id)}">
      </div></div>`
  }

  _qualityBadge(q) {
    return `<span class="q q-${q}">${esc(this.t('q_' + q))}</span>`
  }

  _renderWizard(group, session) {
    const wiz = this._wiz
    if (this._summary && !wiz) return this._renderSummary()
    if (!wiz) {
      const members = this._measurable(group)
      const fmtDate = (ts) => new Date(ts * 1000).toLocaleDateString(this._lang === 'nb' ? 'nb-NO' : 'en-GB')
      const picks = members
        .map((m) => {
          const last = this._lastMeasured(m.target_id)
          const checked = this._picked ? this._picked.has(m.player_id) : true
          return `<label class="pick"><input type="checkbox" data-act="pick" data-id="${esc(m.player_id)}" ${checked ? 'checked' : ''}>
            ${esc(m.name)} ${last ? `<span class="help">(${esc(this.t('wiz_hist', fmtDate(last)))})</span>` : ''}</label>`
        })
        .join('')
      return `
        <h3>${esc(this.t('wiz'))}</h3>
        <p class="help">${esc(this.t('wiz_help'))}</p>
        ${!window.isSecureContext ? `<p class="warn">${esc(this.t('wiz_insecure'))}</p>` : ''}
        <div class="picks"><span class="help">${esc(this.t('wiz_pick'))}</span>${picks}</div>
        <div class="row">
          <label>${esc(this.t('wiz_sound'))}
            <select data-act="sound">
              ${['musical', 'soft', 'noise'].filter((n) => this._data?.signals?.[n]).map((n) => `<option value="${n}" ${n === (this._sound || this._data.default_signal) ? 'selected' : ''}>${esc(this.t('snd_' + n))}</option>`).join('')}
            </select></label>
          <label>${esc(this.t('volume'))} <input type="range" min="5" max="100" value="${this._volume}" data-act="volume-pre"></label>
          <label class="pick"><input type="checkbox" data-act="long" ${this._long ? 'checked' : ''}> ${esc(this.t('wiz_long'))}</label>
        </div>
        <button data-act="wiz-start" class="primary" ${this._busy || session ? 'disabled' : ''}>${esc(this.t('wiz_start'))}</button>`
    }
    if (wiz.phase === 'prepare') return `<h3>${esc(this.t('wiz'))}</h3><p class="info">${esc(wiz.status || '')}</p>`
    const m = wiz.speakers[wiz.idx]
    const per = wiz.checking ? wiz.check : wiz.per[m.player_id]
    const last = wiz.idx === wiz.speakers.length - 1
    const progress = wiz.speakers
      .map((s) => {
        const p = wiz.per[s.player_id]
        const q = p?.agg?.quality
        return `<li class="${s === m ? 'cur' : ''}">${esc(s.name)} ${q ? this._qualityBadge(q) : ''}</li>`
      })
      .join('')
    const rejected = per
      ? Object.entries(per.rejected)
          .map(([k, v]) => `${esc(this.t('rej_' + k))} ×${v}`)
          .join(', ')
      : ''
    const measuring = wiz.phase === 'measuring'
    return `
      <h3>${esc(this.t('wiz'))}</h3>
      <p class="help">${esc(this.t('wiz_floor_value', wiz.floorDb.toFixed(0)))}</p>
      <ol class="steps">${progress}</ol>
      <div class="member">
        <b>${esc(this.t('wiz_go', m.name, wiz.idx + 1, wiz.speakers.length))}</b>
        <p class="help">${esc(this.t('wiz_go_help'))}</p>
        ${per ? `<p>${this._qualityBadge(per.agg?.quality || 'poor')} ${esc(this.t('wiz_measuring', per.agg?.n || 0, TARGET_WINDOWS))}
          ${per.lastSnr !== undefined ? `· ${esc(this.t('wiz_snr', per.lastSnr))}` : ''}</p>` : ''}
        ${rejected ? `<p class="help">${rejected}</p>` : ''}
        ${per && !measuring && per.agg?.quality === 'poor' ? `<p class="warn">${esc(this.t('too_noisy'))}</p>` : ''}
        <div class="row">
          ${measuring ? '' : per ? `<button data-act="wiz-again">${esc(this.t('wiz_remeasure'))}</button>` : `<button data-act="wiz-measure" class="primary">${esc(this.t('wiz_measure'))}</button>`}
          ${!measuring && per && !last && !wiz.checking ? `<button data-act="wiz-next" class="primary">${esc(this.t('wiz_next'))}</button>` : ''}
          ${!measuring && per && last && !wiz.checking ? `<button data-act="wiz-check">${esc(this.t('wiz_check_first', wiz.speakers[0].name))}</button>` : ''}
          ${!measuring && per && ((last && !wiz.checking) || wiz.checkDone) ? `<button data-act="wiz-finish" class="primary">${esc(this.t('wiz_finish'))}</button>` : ''}
          ${measuring ? '' : `<button data-act="wiz-cancel">${esc(this.t('wiz_cancel'))}</button>`}
        </div>
      </div>`
  }

  _renderSummary() {
    const s = this._summary
    const rows = s.group.members
      .filter((m) => m.sendspin)
      .map((m) => {
        const q = s.quality[m.player_id]
        const v = s.proposal[m.target_id]
        const old = v !== undefined && (!q || q === 'poor') ? '*' : ''
        return `<tr><td>${esc(m.name)}</td><td>${q ? this._qualityBadge(q) : '–'}</td><td>${this._delayOf(m)} ms</td><td><b>${v !== undefined ? v + ' ms' + old : '–'}</b></td></tr>`
      })
      .join('')
    const late = s.group.members.filter((m) => !m.delay_supported && (s.proposal[m.target_id] ?? 0) > 0)
    return `
      <h3>${esc(this.t('summary'))}</h3>
      <table><tr><th>${esc(this.t('col_player'))}</th><th>${esc(this.t('col_quality'))}</th><th>${esc(this.t('col_now'))}</th><th>${esc(this.t('col_new'))}</th></tr>${rows}</table>
      ${s.group.members.some((m) => s.proposal[m.target_id] !== undefined && (!s.quality[m.player_id] || s.quality[m.player_id] === 'poor')) ? `<p class="help">${esc(this.t('from_history'))}</p>` : ''}
      <p class="help">${esc(this.t('drift', s.driftPpm.toFixed(0)))} ${s.blocked ? '' : esc(this.t('saved'))}</p>
      ${s.blocked ? `<p class="warn">${esc(s.blocked)}</p>` : ''}
      ${Object.values(s.quality).includes('poor') ? `<p class="warn">${esc(this.t('too_noisy'))}</p>` : ''}
      ${s.notLinked.length ? `<p class="warn">${esc(this.t('not_linked', s.notLinked.join(', ')))}</p>` : ''}
      ${late.map((m) => `<p class="warn">${esc(this.t('cannot_adjust', m.name))}</p>`).join('')}
      ${s.warnings.length ? `<p class="warn">${esc(this.t('restore_warn'))} ${esc(s.warnings.join('; '))}</p>` : ''}
      <div class="row">
        ${Object.keys(s.proposal).length >= 2 ? `<button data-act="apply" class="primary">${esc(this.t('apply'))}</button>` : ''}
        <button data-act="summary-close">${esc(this.t('wiz_cancel'))}</button>
      </div>`
  }

  _bind() {
    const root = this.shadowRoot
    const group = this._groupData()
    const member = (id) => group?.members.find((m) => m.player_id === id)
    root.querySelectorAll('[data-act]').forEach((el) => {
      const act = el.dataset.act
      const on = (ev, fn) => el.addEventListener(ev, fn)
      if (act === 'group') on('change', () => ((this._group = el.value), (this._picked = null), (this._summary = null), this._render()))
      else if (act === 'signal') on('change', () => (this._signal = el.value))
      else if (act === 'volume-pre') on('change', () => (this._volume = Number(el.value)))
      else if (act === 'long') on('change', () => (this._long = el.checked))
      else if (act === 'sound') on('change', () => (this._sound = el.value))
      else if (act === 'pick')
        on('change', () => {
          this._picked ||= new Set(this._measurable(group).map((m) => m.player_id))
          if (el.checked) this._picked.add(el.dataset.id)
          else this._picked.delete(el.dataset.id)
        })
      else if (act === 'volume')
        on('change', () => {
          this._volume = Number(el.value)
          this._call('set_volume', { group_id: this._group, volume: this._volume })
        })
      else if (act === 'start')
        on('click', async () => {
          try {
            this._own = await this._startSession({ group_id: this._group, signal: this._signal, volume: this._volume })
            this._message = null
          } catch (err) {
            this._message = `${this.t('error')}: ${err.message || err}`
          }
          await this._refresh(false)
        })
      else if (act === 'stop')
        on('click', async () => {
          this._own = null
          try {
            const report = await this._stopSession(this._group)
            this._message = report?.warnings?.length ? `${this.t('restore_warn')} ${report.warnings.join('; ')}` : null
          } catch (err) {
            this._message = `${this.t('error')}: ${err.message || err}`
          }
          await this._refresh(true)
        })
      else if (act === 'solo') on('click', () => this._call('solo', { group_id: this._group, player_id: el.dataset.id }))
      else if (act === 'solo-all') on('click', () => this._call('solo', { group_id: this._group }))
      else if (act === 'step')
        on('click', () => {
          const m = member(el.dataset.id)
          if (m) this._setDelay(m, this._delayOf(m) + Number(el.dataset.step))
        })
      else if (act === 'delay-input') {
        // only on commit (enter/blur), never while scrolling past it
        on('focus', () => (this._interacting = true))
        on('change', () => {
          const m = member(el.dataset.id)
          if (m && el.value !== '' && !isNaN(Number(el.value))) this._setDelay(m, Number(el.value))
        })
        on('blur', () => (this._interacting = false))
      } else if (act === 'manual-toggle') on('toggle', () => (this._manualOpen = el.open))
      else if (act === 'wiz-start') on('click', () => this._wizStart())
      else if (act === 'wiz-measure') on('click', () => this._wizMeasure(false))
      else if (act === 'wiz-again') on('click', () => this._wizMeasure(true))
      else if (act === 'wiz-next') on('click', () => this._wizNext())
      else if (act === 'wiz-check') on('click', () => this._wizCheckFirst())
      else if (act === 'wiz-finish') on('click', () => this._wizFinish())
      else if (act === 'wiz-cancel') on('click', () => this._wizAbort(null))
      else if (act === 'apply') on('click', () => this._applySummary())
      else if (act === 'summary-close') on('click', () => ((this._summary = null), this._render()))
    })
  }
}

const STYLE = `
  .card-content { display: flex; flex-direction: column; gap: 8px; }
  h3 { margin: 12px 0 0; font-size: 1.05em; }
  .help { margin: 0; color: var(--secondary-text-color); font-size: 0.9em; }
  .info { margin: 0; padding: 8px; border-radius: 8px; background: var(--secondary-background-color); }
  .warn { margin: 0; padding: 8px; border-radius: 8px; background: rgba(var(--rgb-warning-color, 255,152,0), 0.15); }
  .row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
  .block, label { display: flex; flex-direction: column; gap: 4px; font-size: 0.9em; }
  .row label, label.pick { flex-direction: row; align-items: center; }
  .picks { display: flex; flex-direction: column; gap: 4px; }
  select, button { font: inherit; padding: 8px 12px; border-radius: 8px; border: 1px solid var(--divider-color); background: var(--card-background-color); color: var(--primary-text-color); min-height: 40px; }
  button.primary { background: var(--primary-color); color: var(--text-primary-color, #fff); border: none; }
  button.on { background: var(--accent-color, var(--primary-color)); color: var(--text-primary-color, #fff); }
  button:disabled { opacity: 0.5; }
  .member { border: 1px solid var(--divider-color); border-radius: 10px; padding: 8px; display: flex; flex-direction: column; gap: 6px; }
  .member .head { display: flex; align-items: center; gap: 8px; }
  .member .head b { flex: 1; }
  .value { font-variant-numeric: tabular-nums; }
  input[type=range] { flex: 1; min-width: 120px; }
  input[type=number] { width: 6em; font: inherit; padding: 6px; border-radius: 8px; border: 1px solid var(--divider-color); background: var(--card-background-color); color: var(--primary-text-color); }
  details summary { cursor: pointer; }
  details summary h3 { display: inline; }
  table { width: 100%; border-collapse: collapse; font-size: 0.9em; }
  th, td { text-align: left; padding: 4px; border-bottom: 1px solid var(--divider-color); }
  .steps { margin: 0; padding-left: 20px; }
  .steps li.cur { font-weight: 600; }
  .q { padding: 1px 6px; border-radius: 6px; font-size: 0.85em; }
  .q-good { background: rgba(var(--rgb-success-color, 76,175,80), 0.25); }
  .q-ok { background: rgba(var(--rgb-warning-color, 255,152,0), 0.25); }
  .q-poor { background: rgba(var(--rgb-error-color, 244,67,54), 0.25); }
`

if (!customElements.get('sendspin-sync-card')) {
  customElements.define('sendspin-sync-card', SendspinSyncCard)
  window.customCards = window.customCards || []
  window.customCards.push({
    type: 'sendspin-sync-card',
    name: 'Sendspin Sync',
    description: 'Calibrate the sync delay of Sendspin players, room by room, with the phone microphone.'
  })
}
