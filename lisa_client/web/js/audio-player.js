/**
 * Web Audio playback queue with user-gesture autoplay unlock (`ensureAudio`),
 * AnalyserNode lip-sync envelope extraction, and instant interrupt `flush()`.
 */
(function (global) {
  'use strict';

  const AudioPlayer = {
    _ctx: null,
    _analyser: null,
    _gain: null,
    _freqBins: null,
    _queue: [],
    _activeSource: null,
    _playing: false,
    _volume: 0.8,
    _unlocked: false,
    _rafId: null,
    _onSpeakingChange: null,
    _onItemStart: null,
    _onItemEnd: null,

    init(callbacks) {
      if (callbacks && typeof callbacks === 'object') {
        this._onSpeakingChange = callbacks.onSpeakingChange || null;
        this._onItemStart = callbacks.onItemStart || null;
        this._onItemEnd = callbacks.onItemEnd || null;
      }
      const unlockHandler = () => {
        this.ensureAudio();
      };
      window.addEventListener('pointerdown', unlockHandler, { passive: true });
      window.addEventListener('keydown', unlockHandler, { passive: true });
      window.addEventListener('click', unlockHandler, { passive: true });
      return true;
    },

    _ensureContext() {
      if (!this._ctx) {
        const Ctx = global.AudioContext || global.webkitAudioContext;
        if (!Ctx) return null;
        try {
          this._ctx = new Ctx();
          this._gain = this._ctx.createGain();
          this._gain.gain.value = this._volume;
          this._analyser = this._ctx.createAnalyser();
          this._analyser.fftSize = 256;
          this._analyser.smoothingTimeConstant = 0.45;
          this._freqBins = new Uint8Array(this._analyser.frequencyBinCount);
          this._gain.connect(this._analyser);
          this._analyser.connect(this._ctx.destination);
        } catch (_err) {
          this._ctx = null;
          return null;
        }
      }
      return this._ctx;
    },

    async ensureAudio() {
      const ctx = this._ensureContext();
      if (!ctx) return false;
      try {
        if (ctx.state === 'suspended') {
          await ctx.resume();
        }
        this._unlocked = ctx.state === 'running';
        if (this._unlocked && !this._playing && this._queue.length > 0) {
          this._pumpQueue();
        }
        return this._unlocked;
      } catch (_err) {
        return false;
      }
    },

    setVolume(pctOrUnit) {
      const num = Number(pctOrUnit);
      if (!Number.isFinite(num)) return;
      const clamped = num > 1.0 ? Math.max(0, Math.min(100, num)) / 100.0 : Math.max(0, Math.min(1, num));
      this._volume = clamped;
      if (this._gain && this._ctx) {
        this._gain.gain.setValueAtTime(clamped, this._ctx.currentTime);
      }
    },

    _decodeBase64Safe(b64) {
      if (typeof b64 !== 'string' || !b64.trim()) return null;
      try {
        const clean = b64.replace(/\s+/g, '');
        const raw = atob(clean);
        if (raw.length < 44) return null; // Too short to be valid WAV
        const bytes = new Uint8Array(raw.length);
        for (let i = 0; i < raw.length; i += 1) {
          bytes[i] = raw.charCodeAt(i);
        }
        return bytes;
      } catch (_err) {
        return null;
      }
    },

    enqueue(wavB64, meta) {
      const bytes = this._decodeBase64Safe(wavB64);
      if (!bytes) {
        // Safely ignore corrupt or truncated base64 audio without throwing
        return false;
      }
      this._queue.push({ bytes, meta: meta || {} });
      if (!this._playing) {
        this._pumpQueue();
      }
      return true;
    },

    async _pumpQueue() {
      if (this._playing || this._queue.length === 0) return;

      const ctx = this._ensureContext();
      if (!ctx) {
        this._queue.length = 0;
        return;
      }

      if (ctx.state === 'suspended') {
        try {
          await ctx.resume();
        } catch (_err) {
          // Wait for user gesture unlock; item stays queued safely
          return;
        }
        if (ctx.state === 'suspended') {
          return;
        }
      }

      const item = this._queue.shift();
      if (!item) return;

      this._playing = true;
      try {
        const bufferCopy = item.bytes.buffer.slice(0);
        const audioBuf = await ctx.decodeAudioData(bufferCopy);
        const src = ctx.createBufferSource();
        src.buffer = audioBuf;
        src.connect(this._gain);
        this._activeSource = src;

        if (this._onSpeakingChange) this._onSpeakingChange(true, item.meta);
        if (this._onItemStart) this._onItemStart(item.meta);
        this._startMeter();

        src.onended = () => {
          if (this._activeSource === src) {
            this._activeSource = null;
          }
          this._playing = false;
          if (this._onItemEnd) this._onItemEnd(item.meta);
          const pauseMs = Math.max(0, Number(item.meta.pauseAfterMs || 0));
          if (this._queue.length > 0) {
            setTimeout(() => this._pumpQueue(), pauseMs);
          } else {
            this._stopMeter();
            if (global.AvatarEngine && typeof global.AvatarEngine.setMouthMetrics === 'function') {
              global.AvatarEngine.setMouthMetrics(0.0, 0.0);
            }
            if (this._onSpeakingChange) this._onSpeakingChange(false, item.meta);
          }
        };
        src.start(0);
      } catch (_err) {
        // Corrupt/truncated audio payload: drop item safely and advance queue
        this._activeSource = null;
        this._playing = false;
        this._stopMeter();
        if (global.AvatarEngine && typeof global.AvatarEngine.setMouthMetrics === 'function') {
          global.AvatarEngine.setMouthMetrics(0.0, 0.0);
        }
        if (this._queue.length > 0) {
          this._pumpQueue();
        } else if (this._onSpeakingChange) {
          this._onSpeakingChange(false, item.meta);
        }
      }
    },

    _detectVowelFormants(arr, sampleRate) {
      let totalE = 0;
      for (let i = 0; i < arr.length; i += 1) totalE += arr[i] || 0;
      if (totalE < 8) return { openness: 0.0, form: 0.0 };
      const binHz = (sampleRate || 44100) / 256;
      const bandMean = (loHz, hiHz) => {
        const sIdx = Math.floor(loHz / binHz);
        const eIdx = Math.min(arr.length, Math.ceil(hiHz / binHz));
        let sum = 0;
        for (let i = sIdx; i < eIdx; i += 1) sum += arr[i] || 0;
        return sum / Math.max(1, eIdx - sIdx);
      };
      const f1l = bandMean(200, 400);
      const f1m = bandMean(400, 650);
      const f1h = bandMean(650, 950);
      const f2l = bandMean(700, 1200);
      const f2m = bandMean(1200, 2000);
      const f2h = bandMean(2000, 2800);
      const tot = f1l + f1m + f1h + f2l + f2m + f2h;
      if (tot < 8) return { openness: 0.0, form: 0.0 };
      const n = (v) => v / tot;
      const vowels = [
        { score: n(f1h) * 2.0 + n(f2m) * 1.5, openness: 1.0, form: 0.0 },   // A
        { score: n(f1l) * 2.0 + n(f2h) * 2.0, openness: 0.35, form: 1.0 },  // I
        { score: n(f1l) * 1.8 + n(f2l) * 2.0, openness: 0.45, form: -1.0 }, // U
        { score: n(f1m) * 1.8 + n(f2m) * 1.5, openness: 0.60, form: 0.6 },  // E
        { score: n(f1m) * 1.5 + n(f2l) * 1.8, openness: 0.80, form: -0.6 }, // O
      ];
      let best = vowels[0];
      for (let i = 1; i < vowels.length; i += 1) {
        if (vowels[i].score > best.score) best = vowels[i];
      }
      return { openness: best.openness, form: best.form };
    },

    _startMeter() {
      if (this._rafId !== null) return;
      let prevOpen = 0.0;
      let prevForm = 0.0;
      const tick = () => {
        if (!this._playing || !this._analyser || !this._freqBins) {
          this._rafId = null;
          return;
        }
        this._analyser.getByteFrequencyData(this._freqBins);
        let sqSum = 0;
        for (let i = 0; i < this._freqBins.length; i += 1) {
          const v = (this._freqBins[i] || 0) / 255.0;
          sqSum += v * v;
        }
        const rms = Math.sqrt(sqSum / Math.max(1, this._freqBins.length));
        const vowel = this._detectVowelFormants(this._freqBins, this._ctx ? this._ctx.sampleRate : 44100);
        const ampScale = Math.min(1.0, rms * 5.2);
        const rawOpen = Math.min(1.0, Math.max(ampScale * 0.65, vowel.openness * ampScale));
        const rawForm = Math.max(-1.0, Math.min(1.0, vowel.form * Math.max(0.25, ampScale)));
        prevOpen = prevOpen * 0.42 + rawOpen * 0.58;
        prevForm = prevForm * 0.45 + rawForm * 0.55;
        if (global.AvatarEngine && typeof global.AvatarEngine.setMouthMetrics === 'function') {
          global.AvatarEngine.setMouthMetrics(prevOpen, prevForm);
        }
        this._rafId = global.requestAnimationFrame(tick);
      };
      this._rafId = global.requestAnimationFrame(tick);
    },

    _stopMeter() {
      if (this._rafId !== null) {
        global.cancelAnimationFrame(this._rafId);
        this._rafId = null;
      }
    },

    flush() {
      this._queue.length = 0;
      if (this._activeSource) {
        try {
          this._activeSource.onended = null;
          this._activeSource.stop();
          this._activeSource.disconnect();
        } catch (_err) {
          // ignore
        }
        this._activeSource = null;
      }
      this._playing = false;
      this._stopMeter();
      if (global.AvatarEngine && typeof global.AvatarEngine.setMouthMetrics === 'function') {
        global.AvatarEngine.setMouthMetrics(0.0, 0.0);
      }
      if (this._onSpeakingChange) {
        this._onSpeakingChange(false, {});
      }
    },

    isPlaying() {
      return this._playing;
    },
  };

  global.AudioPlayer = AudioPlayer;
})(window);
