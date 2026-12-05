// Sendspin Sync calibration card. Auto-loaded by the sendspin_sync integration.
import {
  Correlator,
  WORK_RATE,
  measureWindow,
  parseWav,
  planSequence,
  prepareReference,
  proposeDelays,
  selectArrivals
} from './sync-math.js?v=0.1.1'

const STRINGS = {
  en: {
    title: 'Sendspin sync',
    not_configured: 'Sendspin Sync is not set up yet. Add the integration under Settings > Devices & services and enter a Music Assistant token.',
    ma_error: 'Could not read from Music Assistant. Check the integration.',
    no_groups: 'No sync groups found in Music Assistant.',
    group: 'Sync group',
    shared: (name, groups) => `${name} is also in ${groups}. It has one delay for all groups, so a change here affects those groups too.`,
    manual: 'Manual adjustment',
    manual_help: 'Changes apply immediately. A higher value makes the player play earlier (it compensates for its output latency). Use Solo to hear one player at a time.',
    delay: 'Delay',
    status_unsupported: 'This player does not support a sync delay (older Sendspin client or Music Assistant version).',
    status_offline: 'Player is offline. The delay can be changed when it is connected.',
    status_no_sendspin: 'Not a Sendspin player.',
    session: 'Listening session',
    session_help: 'Saves volume, mute and queue for every member, then restores them when you stop.',
    signal: 'Signal',
    sig_clicks: 'Click track',
    sig_chirp: 'Chirp signal',
    sig_none: 'None (keep my music)',
    volume: 'Test volume',
    start: 'Start',
    stop: 'Stop and restore',
    solo: 'Solo',
    all: 'All',
    running_other: (g) => `A session is running for ${g}.`,
    measure: 'Measure with microphone',
    measure_help: 'Stand where you normally listen and hold the phone still. Every speaker in the group must be clearly audible there. Each player is played alone in turn (the others are turned down) while the phone records. Keep the room quiet.',
    measure_start: 'Start measurement',
    insecure: 'The microphone needs a secure connection. Open Home Assistant over HTTPS (or the companion app) to measure.',
    no_mic: 'This browser does not give access to the microphone.',
    step_ref: 'Loading test signal…',
    step_mic: 'Requesting microphone…',
    step_start: 'Starting test signal…',
    step_solo: (name, i, n) => `Recording ${name} (${i}/${n})…`,
    step_restore: 'Restoring players…',
    step_analyse: 'Analysing…',
    too_quiet: (name) => `A recording of ${name} was too quiet and was ignored. Raise the test volume or move closer.`,
    low_conf: (name) => `A recording of ${name} was uncertain (echo or noise) and was ignored.`,
    not_measured: (name) => `${name} could not be measured. Measure again.`,
    drift: (name, ms) => `${name} gave different results in its two recordings (${ms} ms apart). It was probably not heard clearly, so it is left unchanged. Check that it plays and is audible here, then measure again.`,
    results: 'Result',
    col_player: 'Player',
    col_offset: 'Heard after first',
    col_now: 'Now',
    col_new: 'Proposed',
    spread: (ms) => `Difference between first and last player now: ${ms} ms`,
    apply: 'Apply proposal',
    applied: 'Delays saved.',
    cannot_adjust: (name) => `${name} is late but has no adjustable delay, so it cannot be aligned.`,
    error: 'Error',
    restore_warn: 'Restore finished with warnings:'
  },
  nb: {
    title: 'Lydsynk',
    not_configured: 'Sendspin Sync er ikke satt opp ennå. Legg til integrasjonen under Innstillinger > Enheter og tjenester og oppgi et Music Assistant-token.',
    ma_error: 'Fikk ikke lest fra Music Assistant. Sjekk integrasjonen.',
    no_groups: 'Fant ingen synkgrupper i Music Assistant.',
    group: 'Synkgruppe',
    shared: (name, groups) => `${name} er også med i ${groups}. Den har én forsinkelse for alle grupper, så en endring her påvirker også disse.`,
    manual: 'Manuell justering',
    manual_help: 'Endringer gjelder med en gang. Høyere verdi gjør at spilleren spiller tidligere (kompenserer for forsinkelsen i utgangen). Bruk Solo for å høre én spiller om gangen.',
    delay: 'Forsinkelse',
    status_unsupported: 'Denne spilleren støtter ikke synkforsinkelse (eldre Sendspin-klient eller Music Assistant-versjon).',
    status_offline: 'Spilleren er frakoblet. Forsinkelsen kan endres når den er tilkoblet.',
    status_no_sendspin: 'Ikke en Sendspin-spiller.',
    session: 'Lytteøkt',
    session_help: 'Lagrer volum, demping og kø for alle medlemmer og gjenoppretter dem når du avslutter.',
    signal: 'Signal',
    sig_clicks: 'Klikkespor',
    sig_chirp: 'Chirp-signal',
    sig_none: 'Ingen (behold musikken min)',
    volume: 'Testvolum',
    start: 'Start',
    stop: 'Avslutt og gjenopprett',
    solo: 'Solo',
    all: 'Alle',
    running_other: (g) => `En økt kjører for ${g}.`,
    measure: 'Mål med mikrofon',
    measure_help: 'Stå der du vanligvis lytter og hold telefonen i ro. Alle høyttalerne i gruppen må høres tydelig der. Hver spiller spilles alene etter tur (de andre skrus ned) mens telefonen tar opp. Hold det stille i rommet.',
    measure_start: 'Start måling',
    insecure: 'Mikrofonen krever sikker tilkobling. Åpne Home Assistant over HTTPS (eller i appen) for å måle.',
    no_mic: 'Denne nettleseren gir ikke tilgang til mikrofonen.',
    step_ref: 'Henter testsignal…',
    step_mic: 'Ber om mikrofon…',
    step_start: 'Starter testsignal…',
    step_solo: (name, i, n) => `Tar opp ${name} (${i}/${n})…`,
    step_restore: 'Gjenoppretter spillere…',
    step_analyse: 'Analyserer…',
    too_quiet: (name) => `Et opptak av ${name} var for svakt og ble forkastet. Skru opp testvolumet eller gå nærmere.`,
    low_conf: (name) => `Et opptak av ${name} var usikkert (ekko eller støy) og ble forkastet.`,
    not_measured: (name) => `${name} kunne ikke måles. Mål på nytt.`,
    drift: (name, ms) => `${name} ga ulike resultater i de to opptakene (${ms} ms fra hverandre). Den ble trolig ikke hørt tydelig og blir ikke endret. Sjekk at den spiller og høres her, og mål på nytt.`,
    results: 'Resultat',
    col_player: 'Spiller',
    col_offset: 'Høres etter første',
    col_now: 'Nå',
    col_new: 'Forslag',
    spread: (ms) => `Forskjell mellom første og siste spiller nå: ${ms} ms`,
    apply: 'Bruk forslag',
    applied: 'Forsinkelsene er lagret.',
    cannot_adjust: (name) => `${name} kommer for sent, men har ingen justerbar forsinkelse, så den kan ikke justeres inn.`,
    error: 'Feil',
    restore_warn: 'Gjenopprettingen ga advarsler:'
  }
}

const SETTLE_MS = 1000
const WINDOW_MS = 2500
const STARTUP_MS = 4000
const QUIET_RMS = 0.002
const MIN_CONFIDENCE = 1.5

const esc = (s) =>
  String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c])
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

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
    this._log = []
    this._results = null
    this._message = null
    this._interacting = false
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
    }
  }

  connectedCallback() {
    this._poll = setInterval(() => {
      if (!document.hidden && !this._busy) this._refresh(false)
    }, 10000)
  }

  disconnectedCallback() {
    clearInterval(this._poll)
  }

  t(key, ...args) {
    const v = STRINGS[this._lang || 'en'][key] ?? STRINGS.en[key]
    return typeof v === 'function' ? v(...args) : v
  }

  async _refresh(force) {
    if (!this._hass) return
    try {
      this._data = await this._hass.callWS({ type: 'sendspin_sync/state', refresh: !!force })
      this._error = null
    } catch (err) {
      this._error = err.message || String(err)
    }
    const groups = this._data?.groups || []
    if (this._data?.session) this._group = this._data.session.group_id
    if (!groups.find((g) => g.group_id === this._group)) this._group = groups[0]?.group_id || null
    if (!this._interacting) this._render()
  }

  _groupData() {
    return (this._data?.groups || []).find((g) => g.group_id === this._group)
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
      const slider = row.querySelector('input[type=range]')
      if (slider && document.activeElement !== slider) slider.value = String(Math.min(v, 1000))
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

  // ---------------------------------------------------------------- measurement

  async _measure() {
    const group = this._groupData()
    if (!group || this._busy) return
    if (!window.isSecureContext) {
      this._message = this.t('insecure')
      return this._render()
    }
    if (!navigator.mediaDevices?.getUserMedia) {
      this._message = this.t('no_mic')
      return this._render()
    }
    const members = group.members.filter((m) => m.sendspin && m.available)
    if (members.length < 1) return
    this._busy = true
    this._results = null
    this._message = null
    this._log = []
    const log = (s) => {
      this._log.push(s)
      this._render()
    }
    let stream = null
    let ctx = null
    let wakeLock = null
    let sessionStarted = false
    const chunks = []
    let total = 0
    const warnings = []
    try {
      log(this.t('step_ref'))
      const resp = await fetch(this._data.signal_url, { cache: 'force-cache' })
      if (!resp.ok) throw new Error(`signal HTTP ${resp.status}`)
      const wav = parseWav(await resp.arrayBuffer())
      const periodMs = (wav.samples.length / wav.sampleRate) * 1000
      const reference = prepareReference(wav)

      log(this.t('step_mic'))
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false, channelCount: 1 }
      })
      try {
        wakeLock = await navigator.wakeLock?.request('screen')
      } catch (_) {
        wakeLock = null
      }
      ctx = new (window.AudioContext || window.webkitAudioContext)()
      await ctx.resume()
      const source = ctx.createMediaStreamSource(stream)
      const proc = ctx.createScriptProcessor(4096, 1, 1)
      const mute = ctx.createGain()
      mute.gain.value = 0
      proc.onaudioprocess = (e) => {
        const data = new Float32Array(e.inputBuffer.getChannelData(0))
        chunks.push(data)
        total += data.length
      }
      source.connect(proc)
      proc.connect(mute)
      mute.connect(ctx.destination)
      const rate = ctx.sampleRate

      log(this.t('step_start'))
      const plan = planSequence(members.map((m) => m.player_id))
      await this._hass.callService('sendspin_sync', 'start_session', {
        group_id: group.group_id,
        signal: 'chirp',
        volume: this._volume
      })
      sessionStarted = true
      await this._hass.callService('sendspin_sync', 'solo', { group_id: group.group_id, player_id: plan[0] })
      await sleep(STARTUP_MS)

      const windows = []
      let current = plan[0]
      for (let i = 0; i < plan.length; i++) {
        const id = plan[i]
        const m = members.find((x) => x.player_id === id)
        log(this.t('step_solo', m.name, i + 1, plan.length))
        if (id !== current) {
          await this._hass.callService('sendspin_sync', 'solo', { group_id: group.group_id, player_id: id })
          current = id
        }
        await sleep(SETTLE_MS)
        const start = total
        await sleep(WINDOW_MS)
        windows.push({ id, start, length: Math.round((WINDOW_MS / 1000) * rate) })
      }
      await sleep(200)

      log(this.t('step_restore'))
      source.disconnect()
      proc.disconnect()
      const report = await this._stopSession(group.group_id)
      sessionStarted = false
      if (report?.warnings?.length) warnings.push(`${this.t('restore_warn')} ${report.warnings.join('; ')}`)

      log(this.t('step_analyse'))
      await sleep(30)
      const rec = new Float32Array(total)
      let off = 0
      for (const c of chunks) {
        rec.set(c, off)
        off += c.length
      }
      const correlator = new Correlator(reference, WORK_RATE, Math.ceil((WINDOW_MS / 1000) * WORK_RATE) + 64)
      const measured = []
      for (const w of windows) {
        const seg = rec.subarray(w.start, w.start + w.length)
        let energy = 0
        for (let i = 0; i < seg.length; i++) energy += seg[i] * seg[i]
        const rms = Math.sqrt(energy / Math.max(1, seg.length))
        const res = measureWindow(correlator, rec, rate, w.start, w.length)
        measured.push({ id: w.id, arrivalMs: res.arrivalMs, confidence: res.confidence, rms })
        await sleep(0)
      }
      const { arrivals, rejected } = selectArrivals(measured, { minConfidence: MIN_CONFIDENCE, minRms: QUIET_RMS, periodMs })
      for (const r of rejected) {
        const m = members.find((x) => x.player_id === r.id)
        warnings.push(this.t(r.reason === 'too_quiet' ? 'too_quiet' : 'low_conf', m.name))
      }
      for (const m of members) if (!arrivals[m.player_id]) warnings.push(this.t('not_measured', m.name))
      const proposal = proposeDelays(
        members.map((m) => ({ id: m.player_id, arrivalsMs: arrivals[m.player_id] || [], currentDelayMs: this._delayOf(m) }))
      )
      for (const r of proposal.rows) {
        const m = members.find((x) => x.player_id === r.id)
        if (!r.reliable) warnings.push(this.t('drift', m.name, r.repeatSpreadMs.toFixed(1)))
        if (!m.delay_supported && r.proposedMs > 0) warnings.push(this.t('cannot_adjust', m.name))
      }
      this._results = { groupId: group.group_id, proposal, warnings: [...new Set(warnings)] }
      this._log = []
    } catch (err) {
      this._message = `${this.t('error')}: ${err.message || err}`
      if (sessionStarted) {
        try {
          await this._stopSession(group.group_id)
        } catch (_) {}
      }
    } finally {
      stream?.getTracks().forEach((tr) => tr.stop())
      try {
        await ctx?.close()
      } catch (_) {}
      try {
        await wakeLock?.release()
      } catch (_) {}
      this._busy = false
      await this._refresh(true)
    }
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

  async _applyResults() {
    const group = this._groupData()
    if (!this._results || !group) return
    for (const r of this._results.proposal.rows) {
      const m = group.members.find((x) => x.player_id === r.id)
      if (!r.reliable || !m?.entity_id || !m.delay_supported || r.proposedMs === this._delayOf(m)) continue
      await this._hass.callService('number', 'set_value', { entity_id: m.entity_id, value: r.proposedMs })
    }
    this._results = null
    this._message = this.t('applied')
    await this._refresh(true)
  }

  // ---------------------------------------------------------------- rendering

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
    const sessionHere = session && session.group_id === group?.group_id
    const opts = d.groups
      .map((g) => `<option value="${esc(g.group_id)}" ${g.group_id === this._group ? 'selected' : ''}>${esc(g.name)}</option>`)
      .join('')
    const shared = (group?.members || [])
      .filter((m) => m.other_groups?.length)
      .map((m) => `<p class="info">${esc(this.t('shared', m.name, m.other_groups.join(', ')))}</p>`)
      .join('')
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
                 ${['clicks', 'chirp', 'none'].map((s) => `<option value="${s}" ${s === this._signal ? 'selected' : ''}>${esc(this.t('sig_' + s))}</option>`).join('')}
               </select></label>
             <label>${esc(this.t('volume'))} <input type="range" min="0" max="100" value="${this._volume}" data-act="volume-pre"></label>
             <button data-act="start" class="primary" ${this._busy ? 'disabled' : ''}>${esc(this.t('start'))}</button>
           </div>`
    return `
      <label class="block">${esc(this.t('group'))}
        <select data-act="group" ${this._busy || session ? 'disabled' : ''}>${opts}</select></label>
      ${shared}
      ${this._message ? `<p class="info">${esc(this._message)}</p>` : ''}
      <h3>${esc(this.t('session'))}</h3>
      <p class="help">${esc(this.t('session_help'))}</p>
      ${sessionBlock}
      <h3>${esc(this.t('manual'))}</h3>
      <p class="help">${esc(this.t('manual_help'))}</p>
      ${rows}
      <h3>${esc(this.t('measure'))}</h3>
      <p class="help">${esc(this.t('measure_help'))}</p>
      ${!window.isSecureContext ? `<p class="warn">${esc(this.t('insecure'))}</p>` : ''}
      <button data-act="measure" class="primary" ${this._busy || session ? 'disabled' : ''}>${esc(this.t('measure_start'))}</button>
      ${this._log.length ? `<ul class="log">${this._log.map((l) => `<li>${esc(l)}</li>`).join('')}</ul>` : ''}
      ${this._renderResults(group)}`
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
        <input type="range" min="0" max="1000" step="1" value="${Math.min(v, 1000)}" data-act="slider" data-id="${esc(m.player_id)}">
      </div></div>`
  }

  _renderResults(group) {
    const r = this._results
    if (!r || r.groupId !== group?.group_id) return ''
    const name = (id) => group.members.find((m) => m.player_id === id)?.name || id
    const rows = r.proposal.rows
      .map((x) => `<tr><td>${esc(name(x.id))}</td><td>${x.reliable ? x.relativeMs.toFixed(1) + ' ms' : '?'}</td><td>${x.currentDelayMs} ms</td><td><b>${x.reliable ? x.proposedMs + ' ms' : '–'}</b></td></tr>`)
      .join('')
    return `<h3>${esc(this.t('results'))}</h3>
      <p>${esc(this.t('spread', r.proposal.spreadBeforeMs.toFixed(1)))}</p>
      <table><tr><th>${esc(this.t('col_player'))}</th><th>${esc(this.t('col_offset'))}</th><th>${esc(this.t('col_now'))}</th><th>${esc(this.t('col_new'))}</th></tr>${rows}</table>
      ${r.warnings.map((w) => `<p class="warn">${esc(w)}</p>`).join('')}
      ${r.proposal.reliableCount >= 2 ? `<button data-act="apply" class="primary">${esc(this.t('apply'))}</button>` : ''}`
  }

  _bind() {
    const root = this.shadowRoot
    const group = this._groupData()
    const member = (id) => group?.members.find((m) => m.player_id === id)
    root.querySelectorAll('[data-act]').forEach((el) => {
      const act = el.dataset.act
      if (act === 'group') el.addEventListener('change', () => ((this._group = el.value), (this._results = null), this._render()))
      else if (act === 'signal') el.addEventListener('change', () => (this._signal = el.value))
      else if (act === 'volume-pre') el.addEventListener('change', () => (this._volume = Number(el.value)))
      else if (act === 'volume')
        el.addEventListener('change', () => {
          this._volume = Number(el.value)
          this._call('set_volume', { group_id: this._group, volume: this._volume })
        })
      else if (act === 'start')
        el.addEventListener('click', () => this._call('start_session', { group_id: this._group, signal: this._signal, volume: this._volume }))
      else if (act === 'stop')
        el.addEventListener('click', async () => {
          try {
            const report = await this._stopSession(this._group)
            this._message = report?.warnings?.length ? `${this.t('restore_warn')} ${report.warnings.join('; ')}` : null
          } catch (err) {
            this._message = `${this.t('error')}: ${err.message || err}`
          }
          await this._refresh(true)
        })
      else if (act === 'solo') el.addEventListener('click', () => this._call('solo', { group_id: this._group, player_id: el.dataset.id }))
      else if (act === 'solo-all') el.addEventListener('click', () => this._call('solo', { group_id: this._group }))
      else if (act === 'step')
        el.addEventListener('click', () => {
          const m = member(el.dataset.id)
          if (m) this._setDelay(m, this._delayOf(m) + Number(el.dataset.step))
        })
      else if (act === 'slider') {
        el.addEventListener('pointerdown', () => (this._interacting = true))
        el.addEventListener('input', () => {
          const m = member(el.dataset.id)
          if (m) this._setDelay(m, Number(el.value))
        })
        el.addEventListener('change', () => (this._interacting = false))
      } else if (act === 'measure') el.addEventListener('click', () => this._measure())
      else if (act === 'apply') el.addEventListener('click', () => this._applyResults())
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
  .row label { flex-direction: row; align-items: center; }
  select, button { font: inherit; padding: 8px 12px; border-radius: 8px; border: 1px solid var(--divider-color); background: var(--card-background-color); color: var(--primary-text-color); min-height: 40px; }
  button.primary { background: var(--primary-color); color: var(--text-primary-color, #fff); border: none; }
  button.on { background: var(--accent-color, var(--primary-color)); color: var(--text-primary-color, #fff); }
  button:disabled { opacity: 0.5; }
  .member { border: 1px solid var(--divider-color); border-radius: 10px; padding: 8px; display: flex; flex-direction: column; gap: 6px; }
  .member .head { display: flex; align-items: center; gap: 8px; }
  .member .head b { flex: 1; }
  .value { font-variant-numeric: tabular-nums; }
  input[type=range] { flex: 1; min-width: 120px; }
  table { width: 100%; border-collapse: collapse; font-size: 0.9em; }
  th, td { text-align: left; padding: 4px; border-bottom: 1px solid var(--divider-color); }
  .log { margin: 0; padding-left: 18px; color: var(--secondary-text-color); }
`

if (!customElements.get('sendspin-sync-card')) {
  customElements.define('sendspin-sync-card', SendspinSyncCard)
  window.customCards = window.customCards || []
  window.customCards.push({
    type: 'sendspin-sync-card',
    name: 'Sendspin Sync',
    description: 'Calibrate the sync delay of Sendspin players in a Music Assistant sync group.'
  })
}
