/**
 * StarTrail GPWS & Aviation Voice Co-Pilot Audio Engine.
 *
 * Designed specifically for zero dropped altitude callouts (500, 200, 100, 50, 30, 20, 10):
 * - Independent Web Audio synthesizer for instant (<5ms) aviation tones.
 * - Watchdog-protected Web Speech queue that never deadlocks on missed onend events.
 * - Safe 40ms post-cancel delay (works around Chrome/Safari speechSynthesis cancel bug).
 * - Automatic live OS voice discovery + persona presets (Betty, Ship AI, Aviator, Tones Only).
 */

export const VOICE_PERSONAS = {
  betty: {
    label: "Betty (Aviation)",
    rate: 1.12,
    pitch: 0.96,
    use_speech: true,
    use_tones: true,
    prefer: ["Samantha", "Victoria", "Karen", "Microsoft Zira", "Microsoft Aria", "Google US English"],
  },
  ship_ai: {
    label: "Ship AI (Calm)",
    rate: 0.98,
    pitch: 0.86,
    use_speech: true,
    use_tones: true,
    prefer: ["Serena", "Moira", "Tessa", "Microsoft Sonia", "Google UK English Female", "Samantha"],
  },
  aviator: {
    label: "Aviator (Male)",
    rate: 1.08,
    pitch: 0.92,
    use_speech: true,
    use_tones: true,
    prefer: ["Daniel", "Alex", "Oliver", "Microsoft David", "Microsoft Guy", "Google UK English Male"],
  },
  tones_only: {
    label: "Tones Only (No Voice)",
    rate: 1.08,
    pitch: 0.96,
    use_speech: false,
    use_tones: true,
    prefer: [],
  },
};

const ROMAN_MAP = {
  I: "1",
  II: "2",
  III: "3",
  IV: "4",
  V: "5",
  VI: "6",
  VII: "7",
  VIII: "8",
  IX: "9",
  X: "10",
  XI: "11",
  XII: "12",
};

const SC_ROMAN_PREFIX =
  "Nyx|Pyro|Stanton|Terra|Castra|Magnus|Odin|Vega|Hadrian|Hades|Ellis|Sol|Kilian|Davien|Ferron|Nexus|Baker|Centauri|Tayac|Tiber|Horus|Goss|Kiel|Osiris|Delamar|Crusader|Hurston|ArcCorp|microTech|Sector|Zone|Pad|Bay|Deck|Tier|Level|Mark|Mk";

/** Convert Star Citizen Roman numerals (e.g. 'Nyx I', 'Pyro VI', 'Mk II') into spoken numbers for TTS. */
export function normalizeSpeechText(text) {
  if (!text) return "";
  let out = String(text);
  // 1. Expand "Mk" / "MK" followed by Roman numeral or digits -> "Mark <N>"
  out = out.replace(/\bMk\.?\s+(XII|XI|IX|VIII|VII|VI|IV|III|II|I|V|X)\b/gi, (_, r) => {
    return `Mark ${ROMAN_MAP[r.toUpperCase()] || r}`;
  });
  out = out.replace(/\bMk\.?\s+(\d+)\b/gi, "Mark $1");
  // 2. Star Citizen star systems, bodies & designations with single- or multi-char Roman numerals (e.g. Nyx I, Pyro V, Pyro VI)
  const scRe = new RegExp(`\\b(${SC_ROMAN_PREFIX})\\s+(XII|XI|IX|VIII|VII|VI|IV|III|II|I|V|X)\\b`, "gi");
  out = out.replace(scRe, (_, prefix, rom) => `${prefix} ${ROMAN_MAP[rom.toUpperCase()] || rom}`);
  // 3. Any remaining unambiguous multi-char Roman numerals after a word (II, III, IV, VI, VII, VIII, IX, XI, XII)
  out = out.replace(/(\b[A-Za-z]{2,})\s+(XII|XI|IX|VIII|VII|VI|IV|III|II)\b/g, (_, word, rom) => {
    return `${word} ${ROMAN_MAP[rom] || rom}`;
  });
  return out;
}

export class CoPilotAudio {
  constructor() {
    this.ctx = null;
    this.armed = true; // Armed by default so GPWS & Betty callouts work immediately
    this.unlocked = false; // Tracks whether browser autoplay gate has unlocked AudioContext + speechSynthesis
    this.config = {
      enabled: true,
      voice_persona: "betty",
      volume: 0.85,
      voice_rate: 1.08,
      voice_pitch: 0.96,
      voice_name: "",
      use_tones: true,
      use_speech: true,
    };
    this.voices = [];
    this.onVoicesCallbacks = [];
    this.currentPriority = 0;
    this.currentCategory = null;
    this.queue = [];
    this.speaking = false;
    this._watchdog = null;
    this._speakDelayTimer = null;
    this._demoTimers = [];
    this._recentKeys = new Map(); // dedup guard: key|text -> ts_ms
    this._tabId = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    this.onDisarmCallback = null;
    this.onStateChange = null;

    // Multi-tab single-voice coordination: arming in one tab automatically disarms other open StarTrail tabs
    if (typeof window !== "undefined" && "BroadcastChannel" in window) {
      this._bc = new BroadcastChannel("startrail_audio_master");
      this._bc.onmessage = (e) => {
        if (e.data?.type === "claim_audio" && e.data.tabId !== this._tabId && this.armed) {
          this.armed = false;
          this.stopAll();
          if (this.onDisarmCallback) this.onDisarmCallback();
        }
      };
    }

    if (typeof window !== "undefined" && "speechSynthesis" in window) {
      this._loadVoices();
      window.speechSynthesis.onvoiceschanged = () => this._loadVoices();
      // Safari/Chrome sometimes populate voices asynchronously without firing onvoiceschanged
      setTimeout(() => this._loadVoices(), 400);
      setTimeout(() => this._loadVoices(), 1400);
    }

    // Automatically unlock Web Audio on first user gesture if browser autoplay policy starts AudioContext suspended
    if (typeof window !== "undefined") {
      this._installAutoUnlock();
    }
  }

  _installAutoUnlock() {
    this._unlockHandler = (e) => {
      if (!this.armed) return;
      // Let the arm button's own click handler unlock + play confirmation pip cleanly
      if (e?.target?.closest?.("#btn-audio-arm")) return;
      this.unlockFromGesture({ playPip: false });
    };
    window.addEventListener("pointerdown", this._unlockHandler, { capture: true, passive: true });
    window.addEventListener("click", this._unlockHandler, { capture: true, passive: true });
    window.addEventListener("keydown", this._unlockHandler, { capture: true, passive: true });
    window.addEventListener("touchstart", this._unlockHandler, { capture: true, passive: true });
  }

  _removeAutoUnlock() {
    if (!this._unlockHandler) return;
    window.removeEventListener("pointerdown", this._unlockHandler, true);
    window.removeEventListener("click", this._unlockHandler, true);
    window.removeEventListener("keydown", this._unlockHandler, true);
    window.removeEventListener("touchstart", this._unlockHandler, true);
    this._unlockHandler = null;
  }

  /** Unlock both Web Audio and Chromium speechSynthesis inside a real user gesture. */
  unlockFromGesture({ playPip = false } = {}) {
    this._ensureContext();
    if (typeof window !== "undefined" && "speechSynthesis" in window && !this.unlocked) {
      try {
        // Clear any wedged pre-gesture state and prime speechSynthesis inside user activation
        window.speechSynthesis.cancel();
        const primer = new SpeechSynthesisUtterance(" ");
        primer.volume = 0;
        primer.rate = 2;
        window.speechSynthesis.speak(primer);
      } catch (_) {}
    }
    const wasUnlocked = this.unlocked;
    this.unlocked = true;
    this._removeAutoUnlock();
    if (this._bc) this._bc.postMessage({ type: "claim_audio", tabId: this._tabId });
    if (playPip) this.playTone("info_pip");
    if (!wasUnlocked && this.onStateChange) this.onStateChange();
  }

  onVoicesChanged(cb) {
    this.onVoicesCallbacks.push(cb);
    if (this.voices.length) cb(this.voices);
  }

  _loadVoices() {
    if (!("speechSynthesis" in window)) return;
    const raw = window.speechSynthesis.getVoices() || [];
    if (!raw.length) return;
    const sorted = [...raw].sort((a, b) => {
      const aEn = a.lang.toLowerCase().startsWith("en") ? 0 : 1;
      const bEn = b.lang.toLowerCase().startsWith("en") ? 0 : 1;
      return aEn - bEn || a.name.localeCompare(b.name);
    });
    const changed = sorted.length !== this.voices.length;
    this.voices = sorted;
    if (changed) {
      this.onVoicesCallbacks.forEach((cb) => cb(this.voices));
    }
  }

  getVoices() {
    this._loadVoices();
    return this.voices;
  }

  _pickVoice() {
    if (!this.voices.length) this._loadVoices();
    if (this.config.voice_name) {
      const exact = this.voices.find((v) => v.name === this.config.voice_name);
      if (exact) return exact;
    }
    const persona = VOICE_PERSONAS[this.config.voice_persona] || VOICE_PERSONAS.betty;
    for (const p of persona.prefer) {
      const hit = this.voices.find((v) => v.name.includes(p));
      if (hit) return hit;
    }
    return this.voices.find((v) => v.lang.toLowerCase().startsWith("en")) || this.voices[0] || null;
  }

  updateConfig(cfg) {
    this.config = { ...this.config, ...cfg };
  }

  arm(enable = true, { silent = false, fromGesture = false } = {}) {
    this.armed = enable;
    if (enable) {
      if (fromGesture) {
        this.unlockFromGesture({ playPip: !silent });
      } else {
        this._ensureContext();
        if (this._bc) this._bc.postMessage({ type: "claim_audio", tabId: this._tabId });
        if (!silent && this.unlocked) this.playTone("info_pip");
      }
    } else {
      this.stopAll();
    }
    if (this.onStateChange) this.onStateChange();
    return this.armed;
  }

  stopAll() {
    this._demoTimers.forEach((t) => clearTimeout(t));
    this._demoTimers = [];
    clearTimeout(this._watchdog);
    clearTimeout(this._speakDelayTimer);
    this.queue = [];
    this.speaking = false;
    this.currentPriority = 0;
    this.currentCategory = null;
    if ("speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
  }

  _ensureContext() {
    try {
      if (!this.ctx) {
        const AudioCtx = window.AudioContext || window.webkitAudioContext;
        if (AudioCtx) this.ctx = new AudioCtx();
      }
      if (this.ctx) {
        if (this.ctx.state === "running") {
          if (!this.unlocked) {
            this.unlocked = true;
            this._removeAutoUnlock();
            if (this.onStateChange) this.onStateChange();
          }
        } else if (this.ctx.state === "suspended") {
          this.ctx
            .resume()
            .then(() => {
              if (this.ctx && this.ctx.state === "running" && !this.unlocked) {
                this.unlocked = true;
                this._removeAutoUnlock();
                if (this.onStateChange) this.onStateChange();
              }
            })
            .catch(() => {});
        }
      }
    } catch (_) {}
  }

  /** Run a live 500 -> 200 -> 100 -> 50 -> 30 -> 20 -> 10 -> Touchdown audition sequence. */
  runDescentCheck(onAlert) {
    if (!this.armed) this.arm(true);
    this.stopAll();
    const steps = [
      { ms: 0, key: "alt_500", text: "Five hundred.", badge: "500M AGL", tone: "gpws_tick" },
      { ms: 1200, key: "alt_200", text: "Two hundred.", badge: "200M AGL", tone: "gpws_tick" },
      { ms: 2400, key: "alt_100", text: "One hundred.", badge: "100M AGL", tone: "gpws_tick" },
      { ms: 3500, key: "alt_50", text: "Fifty.", badge: "50M AGL", tone: "gpws_tick" },
      { ms: 4450, key: "alt_30", text: "Thirty.", badge: "30M AGL", tone: "gpws_tick" },
      { ms: 5400, key: "alt_20", text: "Twenty.", badge: "20M AGL", tone: "gpws_tick" },
      { ms: 6350, key: "alt_10", text: "Ten.", badge: "10M AGL", tone: "gpws_tick" },
      { ms: 7300, key: "touchdown", text: "Touchdown.", badge: "TOUCHDOWN", tone: "info_pip" },
    ];
    for (const s of steps) {
      const id = setTimeout(() => {
        const alert = {
          id: s.key,
          key: s.key,
          category: "gpws_alt",
          severity: "info",
          priority: 2,
          tone: s.tone,
          text: s.text,
          badge: s.badge,
          ts_ms: Date.now(),
        };
        this.dispatch(alert);
        if (onAlert) onAlert(alert);
      }, s.ms);
      this._demoTimers.push(id);
    }
  }

  /** Dispatch a prioritized GPWS / Co-Pilot alert cleanly without duplicate triggers. */
  dispatch(alert) {
    if (!this.armed || !this.config.enabled) return;
    this._ensureContext();
    // Avoid calling speechSynthesis.speak() before Chromium user activation (which wedges TTS queue!)
    if (!this.unlocked) return;

    // Deduplicate identical event/message bursts within 2.5s so an event never speaks twice
    const nowMs = Date.now();
    const dedupKey = `${alert.key || alert.id || ""}|${alert.text || ""}`;
    const lastMs = this._recentKeys.get(dedupKey) || 0;
    if (nowMs - lastMs < 2500) return;
    this._recentKeys.set(dedupKey, nowMs);

    const prio = alert.priority || 1;
    const isAlt = alert.category === "gpws_alt";

    // Always play the synthesized cockpit tone immediately (independent of speech queue)
    if (this.config.use_tones && alert.tone) {
      this.playTone(alert.tone);
    }

    if (!this.config.use_speech || !alert.text || !("speechSynthesis" in window)) {
      return;
    }

    // If a fresher altitude callout arrives, replace any older queued altitude callout
    // so we always speak the CURRENT height without backing up or dropping.
    if (isAlt) {
      this.queue = this.queue.filter((q) => q.category !== "gpws_alt");
    }

    // Only interrupt active speech when incoming alert is strictly higher priority
    // (or a fresher altitude callout interrupting an older altitude callout)
    const shouldInterrupt =
      this.speaking &&
      (prio > this.currentPriority || (isAlt && this.currentCategory === "gpws_alt"));

    if (shouldInterrupt) {
      clearTimeout(this._watchdog);
      clearTimeout(this._speakDelayTimer);
      window.speechSynthesis.cancel();
      this.speaking = false;
      this.currentPriority = 0;
      this.currentCategory = null;
      // Keep non-stale items; only discard lower-priority items if critical (priority 4)
      if (prio >= 4) {
        this.queue = this.queue.filter((q) => (q.priority || 1) >= 3);
      }
      this.queue.unshift(alert);
      // Small 45ms delay prevents Chrome/Safari cancel()->speak() silent-drop bug
      this._speakDelayTimer = setTimeout(() => this._drainSpeech(), 45);
      return;
    }

    if (!this.queue.some((q) => q.text === alert.text)) {
      this.queue.push(alert);
      this.queue.sort((a, b) => (b.priority || 1) - (a.priority || 1));
    }
    this._drainSpeech();
  }

  _drainSpeech() {
    if (this.speaking || !this.queue.length) return;
    const next = this.queue.shift();
    if (!next) return;

    const spokenText = normalizeSpeechText(next.text);
    const utter = new SpeechSynthesisUtterance(spokenText);
    const voice = this._pickVoice();
    if (voice) utter.voice = voice;

    const baseRate = Number(this.config.voice_rate || 1.08);
    // Slightly brisker cadence for numeric GPWS heights so rapid approaches never lag
    utter.rate = next.category === "gpws_alt" ? Math.min(1.45, baseRate * 1.08) : baseRate;
    utter.pitch = Number(this.config.voice_pitch || 0.96);
    utter.volume = Math.min(1.0, Math.max(0.0, this.config.volume ?? 0.85));

    this.speaking = true;
    this.currentPriority = next.priority || 1;
    this.currentCategory = next.category || null;

    let finished = false;
    const done = () => {
      if (finished) return;
      finished = true;
      clearTimeout(this._watchdog);
      this.speaking = false;
      this.currentPriority = 0;
      this.currentCategory = null;
      if (this.queue.length) {
        this._speakDelayTimer = setTimeout(() => this._drainSpeech(), 35);
      }
    };

    utter.onend = done;
    utter.onerror = done;

    // Watchdog guarantees we can never deadlock if browser fails to emit onend
    const maxMs = Math.max(1600, next.text.length * 85 + 700);
    this._watchdog = setTimeout(done, maxMs);

    window.speechSynthesis.speak(utter);
  }

  /** Synthesize authentic aviation cockpit tones via Web Audio API. */
  playTone(kind) {
    this._ensureContext();
    if (!this.ctx) return;
    const now = this.ctx.currentTime;
    const vol = (this.config.volume ?? 0.85) * 0.28;

    const makeGain = (peak, start, dur) => {
      const g = this.ctx.createGain();
      g.gain.setValueAtTime(0.0001, start);
      g.gain.linearRampToValueAtTime(peak, start + 0.01);
      g.gain.exponentialRampToValueAtTime(0.0001, start + dur);
      g.connect(this.ctx.destination);
      return g;
    };

    if (kind === "whoop_pullup") {
      for (let i = 0; i < 2; i++) {
        const t = now + i * 0.22;
        const osc = this.ctx.createOscillator();
        osc.type = "sawtooth";
        osc.frequency.setValueAtTime(420, t);
        osc.frequency.exponentialRampToValueAtTime(1180, t + 0.17);
        const filter = this.ctx.createBiquadFilter();
        filter.type = "bandpass";
        filter.frequency.value = 950;
        filter.Q.value = 2.0;
        const g = makeGain(vol * 1.1, t, 0.19);
        osc.connect(filter);
        filter.connect(g);
        osc.start(t);
        osc.stop(t + 0.2);
      }
      return;
    }

    if (kind === "missile") {
      for (let i = 0; i < 4; i++) {
        const t = now + i * 0.095;
        const osc = this.ctx.createOscillator();
        osc.type = "square";
        osc.frequency.setValueAtTime(i % 2 === 0 ? 1480 : 1120, t);
        const g = makeGain(vol * 0.8, t, 0.075);
        osc.connect(g);
        osc.start(t);
        osc.stop(t + 0.08);
      }
      return;
    }

    if (kind === "sink_rate" || kind === "master_warning") {
      [960, 720].forEach((f, i) => {
        const t = now + i * 0.13;
        const osc = this.ctx.createOscillator();
        osc.type = "triangle";
        osc.frequency.setValueAtTime(f, t);
        const g = makeGain(vol, t, 0.13);
        osc.connect(g);
        osc.start(t);
        osc.stop(t + 0.14);
      });
      return;
    }

    if (kind === "master_caution") {
      const osc = this.ctx.createOscillator();
      osc.type = "triangle";
      osc.frequency.setValueAtTime(840, now);
      const g = makeGain(vol * 0.85, now, 0.17);
      osc.connect(g);
      osc.start(now);
      osc.stop(now + 0.18);
      return;
    }

    if (kind === "qt_chime") {
      [587.3, 880].forEach((f, i) => {
        const t = now + i * 0.12;
        const osc = this.ctx.createOscillator();
        osc.type = "sine";
        osc.frequency.setValueAtTime(f, t);
        const g = makeGain(vol * 0.8, t, 0.28);
        osc.connect(g);
        osc.start(t);
        osc.stop(t + 0.3);
      });
      return;
    }

    if (kind === "gpws_tick") {
      const osc = this.ctx.createOscillator();
      osc.type = "sine";
      osc.frequency.setValueAtTime(1240, now);
      const g = makeGain(vol * 0.4, now, 0.055);
      osc.connect(g);
      osc.start(now);
      osc.stop(now + 0.06);
      return;
    }

    const osc = this.ctx.createOscillator();
    osc.type = "sine";
    osc.frequency.setValueAtTime(740, now);
    const g = makeGain(vol * 0.45, now, 0.08);
    osc.connect(g);
    osc.start(now);
    osc.stop(now + 0.09);
  }
}
