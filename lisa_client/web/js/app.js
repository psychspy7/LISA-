/**
 * LISA Companion Stage Controller (UI, WebSocket dialog, Tap/PTT mic, Settings, Auth).
 */
(function (global) {
  'use strict';

  const cfg = global.__LISA_CONFIG__ || {};
  let BACKEND_URL = (cfg.backendUrl || 'http://127.0.0.1:8765').replace(/\/+$/, '');
  let WS_URL = cfg.wsUrl || BACKEND_URL.replace(/^http/, 'ws') + '/ws/v1/dialog';
  let AUTH_TOKEN = cfg.token || null;

  const LisaUI = {
    _ws: null,
    _wsReady: false,
    _role: 'visitor',
    _activeTurnId: null,
    _micMode: 'idle',
    _pttHolding: false,
    _pttTimer: null,
    _micPressStarted: 0,
    _subtitleTimer: null,
    _subtitleBuf: '',

    _micStream: null,
    _micCtx: null,
    _micProc: null,
    _micActive: false,

    async start() {
      this.refreshConfig(global.__LISA_CONFIG__, false);
      this._bindDOM();

      if (global.AudioPlayer) {
        global.AudioPlayer.init({
          onSpeakingChange: (speaking) => {
            if (speaking) {
              global.AvatarEngine.setState('speaking');
            } else {
              if (this._ws && this._wsReady && this._activeTurnId) {
                this._sendWs({ type: 'speech_done', turn_id: this._activeTurnId });
              }
              if (global.AvatarEngine.getDebugState().state === 'speaking') {
                global.AvatarEngine.setState('idle');
              }
            }
          },
          onItemStart: (meta) => {
            if (meta && meta.turnId && this._wsReady) {
              this._sendWs({
                type: 'tts_playing',
                turn_id: meta.turnId,
                sentence_id: Number(meta.sentenceId || 0),
                duration_ms: Number(meta.durationMs || 1000),
              });
            }
          },
          onItemEnd: (meta) => {
            if (meta && meta.turnId && this._wsReady) {
              this._sendWs({
                type: 'tts_finished',
                turn_id: meta.turnId,
                sentence_id: Number(meta.sentenceId || 0),
              });
            }
          },
        });
      }

      if (global.AvatarEngine) {
        await global.AvatarEngine.init(document.getElementById('pixi-container'), 'assets/lisa/rig.json');
      }

      this._connectWsWithBackoff(800);
    },

    _bindDOM() {
      const micBtn = document.getElementById('mic-btn');
      const pttBtn = document.getElementById('ptt-btn');
      const stopBtn = document.getElementById('stop-btn');
      const sendBtn = document.getElementById('send-btn');
      const chatInput = document.getElementById('chat-input');
      const settingsBtn = document.getElementById('settings-btn');
      const settingsDrawer = document.getElementById('settings-drawer');
      const closeSettings = document.getElementById('close-settings-btn');
      const volumeSlider = document.getElementById('volume-slider');
      const ownerBtn = document.getElementById('owner-btn');
      const authModal = document.getElementById('auth-modal');
      const authSubmit = document.getElementById('auth-submit-btn');
      const authCancel = document.getElementById('auth-cancel-btn');
      const saveSettingsBtn = document.getElementById('save-settings-btn');

      // Pointer gaze tracking
      document.addEventListener('mousemove', (e) => {
        if (!global.AvatarEngine) return;
        const nx = (e.clientX / Math.max(1, window.innerWidth)) * 2 - 1;
        const ny = (e.clientY / Math.max(1, window.innerHeight)) * 2 - 1;
        global.AvatarEngine.setPointerGaze(nx, ny);
      });

      // Tap-to-Talk mic toggle
      if (micBtn) {
        micBtn.addEventListener('click', () => {
          const cur = global.AvatarEngine.getDebugState().state;
          this._setMicListening(cur !== 'listening');
        });
      }

      // Hold-for-PTT (ignores micro-taps under 150ms)
      if (pttBtn) {
        pttBtn.addEventListener('mousedown', () => {
          clearTimeout(this._pttTimer);
          this._pttHolding = false;
          this._pttTimer = setTimeout(() => {
            this._pttHolding = true;
            this._setMicListening(true);
          }, 150);
        });
        const releasePtt = () => {
          clearTimeout(this._pttTimer);
          if (this._pttHolding || global.AvatarEngine.getDebugState().state === 'listening') {
            this._pttHolding = false;
            this._setMicListening(false);
          }
        };
        pttBtn.addEventListener('mouseup', releasePtt);
        pttBtn.addEventListener('mouseleave', releasePtt);
      }

      // Stop / barge-in button
      if (stopBtn) {
        stopBtn.addEventListener('click', () => {
          if (global.AudioPlayer) global.AudioPlayer.flush();
          this._sendWs({ type: 'interrupt' });
          this.setThinking(false);
          if (global.AvatarEngine) global.AvatarEngine.setState('idle');
        });
      }

      if (sendBtn && chatInput) {
        sendBtn.addEventListener('click', () => this.sendUserText(chatInput.value));
        chatInput.addEventListener('keydown', (e) => {
          if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            this.sendUserText(chatInput.value);
          }
        });
      }

      if (settingsBtn && settingsDrawer) {
        settingsBtn.addEventListener('click', () => {
          settingsDrawer.classList.toggle('open');
        });
      }
      if (closeSettings && settingsDrawer) {
        closeSettings.addEventListener('click', () => settingsDrawer.classList.remove('open'));
      }
      if (volumeSlider) {
        volumeSlider.addEventListener('input', () => {
          const clamped = Math.max(0, Math.min(100, Number(volumeSlider.value) || 0));
          volumeSlider.value = String(clamped);
          if (global.AudioPlayer) global.AudioPlayer.setVolume(clamped);
        });
      }

      if (saveSettingsBtn) {
        saveSettingsBtn.addEventListener('click', async () => {
          const urlInput = document.getElementById('cfg-backend-url');
          const proSelect = document.getElementById('cfg-proactive');
          if (urlInput && urlInput.value.trim()) {
            BACKEND_URL = urlInput.value.trim().replace(/\/+$/, '');
            WS_URL = BACKEND_URL.replace(/^http/, 'ws') + '/ws/v1/dialog';
            this._reconnectWs();
          }
          if (AUTH_TOKEN && proSelect) {
            try {
              await fetch(`${BACKEND_URL}/api/v1/settings`, {
                method: 'PUT',
                headers: {
                  'Content-Type': 'application/json',
                  Authorization: `Bearer ${AUTH_TOKEN}`,
                },
                body: JSON.stringify({ proactive_frequency: proSelect.value }),
              });
            } catch (_err) {
              // ignore network errors in offline mode
            }
          }
          if (settingsDrawer) settingsDrawer.classList.remove('open');
        });
      }

      if (ownerBtn && authModal) {
        ownerBtn.addEventListener('click', () => authModal.classList.add('open'));
      }
      if (authCancel && authModal) {
        authCancel.addEventListener('click', () => authModal.classList.remove('open'));
      }
      if (authSubmit) {
        authSubmit.addEventListener('click', async () => {
          const passEl = document.getElementById('auth-passcode');
          if (!passEl) return;
          try {
            const resp = await fetch(`${BACKEND_URL}/api/v1/auth/login`, {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ role: 'owner', secret: passEl.value }),
            });
            if (!resp.ok) throw new Error('Unauthorized');
            const data = await resp.json();
            AUTH_TOKEN = data.token;
            this._role = data.role;
            if (authModal) authModal.classList.remove('open');
            this._reconnectWs();
          } catch (_err) {
            const errEl = document.getElementById('auth-error');
            if (errEl) errEl.style.display = 'block';
          }
        });
      }
    },

    refreshConfig(nextCfg, reconnect = true) {
      if (!nextCfg || typeof nextCfg !== 'object') return;
      const nextBackend = nextCfg.backendUrl ? String(nextCfg.backendUrl).replace(/\/+$/, '') : BACKEND_URL;
      const nextWs = nextCfg.wsUrl || nextBackend.replace(/^http/, 'ws') + '/ws/v1/dialog';
      const nextTok = nextCfg.token !== undefined ? nextCfg.token : AUTH_TOKEN;
      const changed = nextWs !== WS_URL || nextTok !== AUTH_TOKEN;
      BACKEND_URL = nextBackend;
      WS_URL = nextWs;
      AUTH_TOKEN = nextTok;
      const urlInput = document.getElementById('cfg-backend-url');
      if (urlInput) urlInput.value = BACKEND_URL;
      if (reconnect && changed && this._ws) {
        this._reconnectWs();
      }
    },

    async _startMicCapture() {
      if (this._micActive || !global.navigator || !global.navigator.mediaDevices || !global.navigator.mediaDevices.getUserMedia) {
        return;
      }
      try {
        const stream = await global.navigator.mediaDevices.getUserMedia({ audio: true });
        if (!this._micActive) {
          stream.getTracks().forEach((t) => t.stop());
          return;
        }
        const Ctx = global.AudioContext || global.webkitAudioContext;
        if (!Ctx) return;
        const ctx = new Ctx();
        const src = ctx.createMediaStreamSource(stream);
        const proc = ctx.createScriptProcessor(2048, 1, 1);
        const targetRate = 16000;
        proc.onaudioprocess = (ev) => {
          if (!this._micActive || !this._wsReady) return;
          const inp = ev.inputBuffer.getChannelData(0);
          const ratio = ctx.sampleRate / targetRate;
          const outLen = Math.max(1, Math.floor(inp.length / ratio));
          const pcm = new Int16Array(outLen);
          for (let i = 0; i < outLen; i += 1) {
            const sample = inp[Math.min(inp.length - 1, Math.floor(i * ratio))];
            const s = Math.max(-1, Math.min(1, sample));
            pcm[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
          }
          const bytes = new Uint8Array(pcm.buffer);
          let bin = '';
          for (let i = 0; i < bytes.length; i += 1) bin += String.fromCharCode(bytes[i]);
          this._sendWs({ type: 'audio_chunk', pcm16_b64: global.btoa(bin), sample_rate: targetRate });
        };
        src.connect(proc);
        const zeroGain = ctx.createGain();
        zeroGain.gain.value = 0;
        proc.connect(zeroGain);
        zeroGain.connect(ctx.destination);
        this._micStream = stream;
        this._micCtx = ctx;
        this._micProc = proc;
      } catch (_err) {
        // Headless CI or device without microphone remains calm in listening UI state
      }
    },

    _stopMicCapture(commitAudio) {
      if (this._micProc) {
        try { this._micProc.disconnect(); } catch (_e) {}
        this._micProc = null;
      }
      if (this._micCtx) {
        try { this._micCtx.close(); } catch (_e) {}
        this._micCtx = null;
      }
      if (this._micStream) {
        try { this._micStream.getTracks().forEach((t) => t.stop()); } catch (_e) {}
        this._micStream = null;
      }
      if (commitAudio && this._wsReady) {
        this._sendWs({ type: 'audio_commit' });
      }
    },

    _setMicListening(on) {
      const wantOn = Boolean(on);
      if (global.AudioPlayer) global.AudioPlayer.ensureAudio();
      const micBtn = document.getElementById('mic-btn');
      if (micBtn) micBtn.classList.toggle('listening', wantOn);
      if (global.AvatarEngine) {
        global.AvatarEngine.setState(wantOn ? 'listening' : 'idle');
      }
      if (wantOn && !this._micActive) {
        this._micActive = true;
        this._startMicCapture();
      } else if (!wantOn && this._micActive) {
        this._micActive = false;
        this._stopMicCapture(true);
      }
    },

    setThinking(on) {
      const el = document.getElementById('thinking-indicator');
      if (el) el.classList.toggle('visible', Boolean(on));
      if (global.AvatarEngine) {
        const cur = global.AvatarEngine.getDebugState().state;
        if (on) {
          global.AvatarEngine.setState('thinking');
        } else if (cur === 'thinking') {
          global.AvatarEngine.setState('idle');
        }
      }
    },

    // Strictly uses textContent to guarantee XSS immunity
    setSubtitle(text) {
      const pill = document.getElementById('subtitle-pill');
      if (!pill) return;
      const clean = String(text == null ? '' : text);
      this._subtitleBuf = clean;
      pill.textContent = clean;
      pill.classList.toggle('visible', clean.length > 0);
      clearTimeout(this._subtitleTimer);
      if (clean) {
        this._subtitleTimer = setTimeout(() => this.setSubtitle(''), 10000);
      }
    },

    sendUserText(text) {
      if (global.AudioPlayer) global.AudioPlayer.ensureAudio();
      const trimmed = String(text || '').trim();
      if (!trimmed) return;
      const input = document.getElementById('chat-input');
      if (input) input.value = '';
      if (!this._wsReady) {
        this.setSubtitle('Backend offline — resting locally until server reconnects.');
        return;
      }
      this.setThinking(true);
      this._sendWs({ type: 'user_text', text: trimmed, session_id: 'default' });
    },

    _sendWs(payload) {
      if (this._ws && this._ws.readyState === WebSocket.OPEN) {
        this._ws.send(JSON.stringify(payload));
      }
    },

    _reconnectWs() {
      if (this._ws) {
        try { this._ws.close(); } catch (_e) {}
      }
      this._connectWsWithBackoff(500);
    },

    _connectWsWithBackoff(delayMs) {
      const dot = document.getElementById('status-dot');
      const label = document.getElementById('conn-label');
      const url = AUTH_TOKEN ? `${WS_URL}?token=${encodeURIComponent(AUTH_TOKEN)}` : WS_URL;

      let socket;
      try {
        socket = new WebSocket(url);
      } catch (_err) {
        if (dot) dot.className = 'status-dot offline';
        if (label) label.textContent = 'Offline';
        if (global.AvatarEngine && !global.AvatarEngine.getDebugState().error) {
          global.AvatarEngine.setState('offline');
        }
        setTimeout(() => this._connectWsWithBackoff(Math.min(15000, delayMs * 2)), delayMs);
        return;
      }

      this._ws = socket;
      socket.onopen = () => {
        this._wsReady = true;
        if (dot) dot.className = 'status-dot online';
        if (label) label.textContent = 'Connected';
        if (global.AvatarEngine) global.AvatarEngine.setState('idle');
        this._sendWs({
          type: 'hello',
          client_version: '0.1.0',
          capabilities: { audio: true, camera_consent: false, esp32: false },
        });
      };

      socket.onmessage = (evt) => {
        try {
          const msg = JSON.parse(evt.data);
          this._handleServerMsg(msg);
        } catch (_err) {}
      };

      socket.onclose = () => {
        this._wsReady = false;
        if (dot) dot.className = 'status-dot offline';
        if (label) label.textContent = 'Offline';
        setTimeout(() => this._connectWsWithBackoff(Math.min(15000, delayMs * 2)), delayMs);
      };

      socket.onerror = () => {
        if (dot) dot.className = 'status-dot offline';
      };
    },

    _handleServerMsg(msg) {
      switch (msg.type) {
        case 'ready':
          this._role = msg.role || 'visitor';
          break;
        case 'filler':
          this._activeTurnId = msg.turn_id;
          this.setThinking(false);
          this.setSubtitle(msg.text || '');
          if (global.AvatarEngine && msg.emotion) global.AvatarEngine.setEmotion(msg.emotion);
          break;
        case 'ai_begin':
          this._activeTurnId = msg.turn_id;
          this._subtitleBuf = '';
          this.setThinking(false);
          if (global.AvatarEngine) global.AvatarEngine.setState('speaking');
          break;
        case 'ai_chunk':
          this.setSubtitle(this._subtitleBuf + (msg.text || ''));
          if (global.AvatarEngine) {
            if (msg.emotion) global.AvatarEngine.setEmotion(msg.emotion);
            if (msg.gesture) global.AvatarEngine.triggerGesture(msg.gesture);
          }
          break;
        case 'ai_end':
          this.setThinking(false);
          if (msg.full_text) this.setSubtitle(msg.full_text);
          if (global.AvatarEngine) {
            if (msg.emotion) global.AvatarEngine.setEmotion(msg.emotion);
            if (msg.gesture) global.AvatarEngine.triggerGesture(msg.gesture);
            if (!global.AudioPlayer || !global.AudioPlayer.isPlaying()) {
              global.AvatarEngine.setState('idle');
            }
          }
          break;
        case 'tts_audio':
          if (global.AudioPlayer && msg.audio_b64) {
            global.AudioPlayer.enqueue(msg.audio_b64, {
              turnId: msg.turn_id,
              sentenceId: msg.sentence_id,
              emotion: msg.emotion,
              pauseAfterMs: msg.pause_after_ms || 0,
            });
          }
          break;
        case 'interrupted':
          this.setThinking(false);
          if (global.AudioPlayer) global.AudioPlayer.flush();
          if (global.AvatarEngine) global.AvatarEngine.setState('idle');
          break;
        default:
          break;
      }
    },
  };

  // Keep thinking indicator automatically synced if AvatarEngine.setState('thinking') is called directly
  if (global.AvatarEngine) {
    const origSetState = global.AvatarEngine.setState.bind(global.AvatarEngine);
    global.AvatarEngine.setState = function (st) {
      origSetState(st);
      const ind = document.getElementById('thinking-indicator');
      if (ind) {
        ind.classList.toggle('visible', global.AvatarEngine.getDebugState().state === 'thinking');
      }
    };
  }

  global.LisaUI = LisaUI;
  window.addEventListener('DOMContentLoaded', () => LisaUI.start());
})(window);
