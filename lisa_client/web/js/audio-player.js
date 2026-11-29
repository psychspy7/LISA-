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

    _startMeter() {
      if (this._rafId !== null) return;
      const tick = () => {
        if (!this._playing || !this._analyser || !this._freqBins) {
          this._rafId = null;
          return;
        }
        this._analyser.getByteFrequencyData(this._freqBins);
        // Low-band energy -> mouth open Y; mid/high formant ratio -> mouth form X
        let low = 0;
        let high = 0;
        for (let i = 1; i < 8; i += 1) low += this._freqBins[i] || 0;
        for (let i = 8; i < 24; i += 1) high += this._freqBins[i] || 0;
        const openY = Math.min(1.0, (low / (7 * 255)) * 2.1);
        const midRatio = (high / Math.max(1, low + high)) * 2.0 - 0.5;
        const formX = Math.max(-1.0, Math.min(1.0, midRatio));
        if (global.AvatarEngine && typeof global.AvatarEngine.setMouthMetrics === 'function') {
          global.AvatarEngine.setMouthMetrics(openY, formX);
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
