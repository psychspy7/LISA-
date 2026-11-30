/**
 * LISA Companion Stage Controller (UI, WebSocket dialog, Zoom, Blur, Mic, Cloudflare Settings, Auth).
 */
(function (global) {
  'use strict';

  const cfg = global.__LISA_CONFIG__ || {};
  let BACKEND_URL = (cfg.backendUrl || 'http://127.0.0.1:8765').replace(/\/+$/, '');
  let WS_URL = cfg.wsUrl || BACKEND_URL.replace(/^http/, 'ws') + '/ws/v1/dialog';
  let AUTH_TOKEN = cfg.token || null;

  const UI_PREFS_KEY = 'lisa_ui_prefs_v1';

  const LisaUI = {
    _ws: null,
    _wsReady: false,
    _role: 'visitor',
    _activeTurnId: null,
    _pttHolding: false,
    _pttTimer: null,
    _subtitleTimer: null,
    _subtitleBuf: '',

    _micStream: null,
    _micCtx: null,
    _micProc: null,
    _micActive: false,
    _hasBackendCfg: Boolean(cfg.backendUrl || cfg.wsUrl || cfg.token),
    _splashKeyHandler: null,

    _loadUiPrefs() {
      try {
        const raw = global.localStorage && global.localStorage.getItem(UI_PREFS_KEY);
        if (!raw) return {};
        const parsed = JSON.parse(raw);
        return parsed && typeof parsed === 'object' ? parsed : {};
      } catch (_err) {
        return {};
      }
    },

    _saveUiPrefs(patch) {
      try {
        if (!global.localStorage) return;
        const next = { ...this._loadUiPrefs(), ...(patch || {}) };
        global.localStorage.setItem(UI_PREFS_KEY, JSON.stringify(next));
      } catch (_err) {}
    },

    _syncStopButton(active) {
      const stopBtn = document.getElementById('stop-btn');
      if (stopBtn) stopBtn.classList.toggle('idle-dim', !active);
    },

    _syncConnLabel() {
      const label = document.getElementById('conn-label');
      if (!label) return;
      if (!this._wsReady) {
        label.textContent = 'Offline';
      } else {
        label.textContent = this._role === 'owner' ? 'Owner · Connected' : 'Connected';
      }
    },

    async start() {
      this._initBootSplash();
      const prefs = this._loadUiPrefs();
      if (!this._hasBackendCfg && prefs.backendUrl && typeof prefs.backendUrl === 'string') {
        this.refreshConfig({ backendUrl: prefs.backendUrl }, false);
      }
      this.refreshConfig(global.__LISA_CONFIG__, false);
      this._bindDOM();

      if (global.AudioPlayer) {
        global.AudioPlayer.init({
          onSpeakingChange: (speaking) => {
            this._syncStopButton(speaking);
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

      if (Number.isFinite(Number(prefs.volume))) {
        const vol = Math.max(0, Math.min(100, Number(prefs.volume)));
        const volEl = document.getElementById('volume-slider');
        if (volEl) volEl.value = String(vol);
        if (global.AudioPlayer) global.AudioPlayer.setVolume(vol);
      }
      if (Number.isFinite(Number(prefs.bgBlur))) {
        const blurPx = Math.max(0, Math.min(40, Number(prefs.bgBlur)));
        const blurEl = document.getElementById('cfg-bg-blur');
        if (blurEl) blurEl.value = String(blurPx);
        document.documentElement.style.setProperty('--bg-blur', `${blurPx}px`);
      }

      if (global.AvatarEngine) {
        if (prefs.outfit === 'classic' || prefs.outfit === 'dress') {
          const outfitEl = document.getElementById('cfg-outfit');
          if (outfitEl) outfitEl.value = prefs.outfit;
          global.AvatarEngine.setOutfit(prefs.outfit);
        }
        if (Number.isFinite(Number(prefs.userZoom))) {
          global.AvatarEngine.setUserZoom(Number(prefs.userZoom));
          this._updateZoomLabel();
        }
        // Defer WebGL/Canvas init by one tick so document.readyState reaches 'complete' immediately
        setTimeout(() => {
          global.AvatarEngine.init(document.getElementById('pixi-container'), 'assets/lisa/rig.json');
        }, 0);
      }

      this._connectWsWithBackoff(800);
    },

    _initBootSplash() {
      const splash = document.getElementById('boot-splash');
      const video = document.getElementById('splash-video');
      const bar = document.getElementById('splash-progress-fill');
      const status = document.getElementById('splash-status-text');
      const skipBtn = document.getElementById('splash-skip-btn');
      const params = new URLSearchParams(global.location.search || '');
      const splashParam = params.get('splash') || '';
      const forceSplash = splashParam === '1' || splashParam === 'hold';
      const holdSplash = splashParam === 'hold';
      const noSplash = params.get('nosplash') === '1';
      const isAutomated = Boolean(global.navigator && global.navigator.webdriver) && !forceSplash;

      const videoSrc = video ? (video.getAttribute('src') || video.dataset.src || '') : '';
      global.__LISA_BOOT_SPLASH__ = {
        videoSrc: videoSrc || null,
        emblemSrc: 'assets/lisa-icon-256.png',
        visible: Boolean(splash && !noSplash && !isAutomated),
        dismissed: Boolean(!splash || noSplash || isAutomated),
      };

      if (!splash || noSplash || isAutomated) {
        if (splash) {
          splash.classList.add('is-hidden');
          splash.style.display = 'none';
        }
        return;
      }

      if (video && !video.getAttribute('src') && videoSrc) {
        video.setAttribute('preload', 'auto');
        video.setAttribute('src', videoSrc);
      }

      if (skipBtn) {
        skipBtn.addEventListener('click', () => this.dismissSplash(), { once: true });
      }
      if (!holdSplash) {
        this._splashKeyHandler = (e) => {
          if (e.key === 'Escape' || e.key === 'Enter') {
            this.dismissSplash();
          }
        };
        document.addEventListener('keydown', this._splashKeyHandler);
      }

      let pct = 28;
      const timer = global.setInterval(() => {
        const avatarReady = Boolean(global.AvatarEngine && global.AvatarEngine.getDebugState().frameCount >= 4);
        pct = Math.min(avatarReady ? 94 : 78, pct + (avatarReady ? 16 : 8));
        if (bar) bar.style.width = `${pct}%`;
        if (status && avatarReady) {
          status.textContent = 'KITTY CORP neural stage ready — entering…';
        }
      }, 240);

      const finish = () => {
        global.clearInterval(timer);
        if (bar) bar.style.width = '100%';
        if (!holdSplash) this.dismissSplash();
      };

      if (video) {
        if (holdSplash) video.loop = true;
        video.addEventListener('ended', finish, { once: true });
        video.addEventListener('error', () => global.setTimeout(finish, 900), { once: true });
        try {
          const p = video.play();
          if (p && typeof p.catch === 'function') p.catch(() => {});
        } catch (_err) {}
      }

      // Safety cap so stage always opens promptly even if autoplay is stalled or video is long
      if (!holdSplash) {
        this._splashMaxTimer = global.setTimeout(finish, 3800);
      }
    },

    dismissSplash() {
      if (this._splashMaxTimer) {
        global.clearTimeout(this._splashMaxTimer);
        this._splashMaxTimer = null;
      }
      if (this._splashKeyHandler) {
        document.removeEventListener('keydown', this._splashKeyHandler);
        this._splashKeyHandler = null;
      }
      const splash = document.getElementById('boot-splash');
      if (!splash || splash.classList.contains('is-hidden')) return;
      const bar = document.getElementById('splash-progress-fill');
      if (bar) bar.style.width = '100%';
      splash.classList.add('is-fading');
      if (global.__LISA_BOOT_SPLASH__) {
        global.__LISA_BOOT_SPLASH__.visible = false;
        global.__LISA_BOOT_SPLASH__.dismissed = true;
      }
      global.setTimeout(() => {
        splash.classList.add('is-hidden');
        splash.style.display = 'none';
      }, 560);
    },

    _updateZoomLabel() {
      const resetBtn = document.getElementById('zoom-reset-btn');
      if (resetBtn && global.AvatarEngine && typeof global.AvatarEngine.getUserZoom === 'function') {
        const pct = Math.round(global.AvatarEngine.getUserZoom() * 100);
        resetBtn.textContent = `${pct}%`;
      }
    },

    _setSettingsStatus(text, isError = false) {
      const el = document.getElementById('settings-status');
      if (!el) return;
      el.textContent = text || '';
      el.style.color = isError ? '#ff7b8f' : '#d9a7b3';
    },

    async _hydrateOwnerSettings() {
      if (!AUTH_TOKEN || this._role !== 'owner') return;
      try {
        const resp = await fetch(`${BACKEND_URL}/api/v1/settings`, {
          headers: { Authorization: `Bearer ${AUTH_TOKEN}` },
        });
        if (!resp.ok) return;
        const data = await resp.json();
        const prov = data.providers || {};
        const prof = data.user_profile || {};
        const pers = data.persona || {};

        const setVal = (id, val) => {
          const el = document.getElementById(id);
          if (el && val !== undefined && val !== null && val !== '') el.value = String(val);
        };
        setVal('cfg-proactive', data.proactive_frequency || 'normal');
        setVal('cfg-user-name', prof.name);
        setVal('cfg-user-city', prof.city);
        setVal('cfg-llm-provider', prov.llm_provider);
        setVal('cfg-llm-model', prov.llm_model);
        setVal('cfg-llm-base-url', prov.llm_base_url);
        setVal('cfg-kitty-url', prov.kitty_ai_url);
        setVal('cfg-cf-account-id', prov.cloudflare_account_id);
        setVal('cfg-tts-provider', prov.tts_provider);
        setVal('cfg-tts-voice', prov.tts_voice);
        setVal('cfg-tts-model', prov.tts_model);
        setVal('cfg-tts-base-url', prov.tts_base_url);
        setVal('cfg-stt-provider', prov.stt_provider);
        setVal('cfg-unfiltered', pers.unfiltered_mode === false ? 'false' : 'true');
        setVal('cfg-style-notes', pers.style_notes);
        if (pers.outfit) {
          setVal('cfg-outfit', pers.outfit);
          if (global.AvatarEngine && typeof global.AvatarEngine.setOutfit === 'function') {
            global.AvatarEngine.setOutfit(pers.outfit);
          }
        }

        const keyPlaceholders = {
          'cfg-cf-api-key': 'cloudflare_api_key',
          'cfg-openai-key': 'openai_api_key',
          'cfg-openrouter-key': 'openrouter_api_key',
          'cfg-groq-key': 'groq_api_key',
          'cfg-gemini-key': 'gemini_api_key',
          'cfg-elevenlabs-key': 'elevenlabs_api_key',
          'cfg-fish-key': 'fish_api_key',
          'cfg-kitty-token': 'kitty_ai_token',
        };
        const mk = prov.masked_keys || {};
        for (const [elId, secretName] of Object.entries(keyPlaceholders)) {
          const el = document.getElementById(elId);
          if (el && mk[secretName]) {
            el.placeholder = `Saved (${mk[secretName]}) · enter to replace`;
          }
        }
        await this._refreshKittyStatus();
        await this._hydrateMemories();
      } catch (_err) {
        // ignore network issues while offline
      }
    },

    async _loadModelCatalog() {
      try {
        const resp = await fetch(`${BACKEND_URL}/api/v1/models`);
        if (!resp.ok) return;
        const cat = await resp.json();
        const fillList = (listId, items) => {
          const dl = document.getElementById(listId);
          if (!dl || !Array.isArray(items)) return;
          dl.textContent = '';
          for (const item of items) {
            if (!item || !item.id) continue;
            const opt = document.createElement('option');
            opt.value = String(item.id);
            opt.label = item.label ? `${item.label} (${item.provider || ''})` : String(item.id);
            dl.appendChild(opt);
          }
        };
        fillList('llm-model-options', cat.llm);
        fillList('tts-model-options', cat.tts);
      } catch (_err) {}
    },

    async _hydrateMemories() {
      const listEl = document.getElementById('memory-list');
      const addRow = document.getElementById('memory-add-row');
      if (!listEl) return;
      if (!AUTH_TOKEN || this._role !== 'owner') {
        if (addRow) addRow.style.display = 'none';
        listEl.textContent = 'Owner login required to manage deliberate memories.';
        return;
      }
      if (addRow) addRow.style.display = 'flex';
      try {
        const resp = await fetch(`${BACKEND_URL}/api/v1/memory`, {
          headers: { Authorization: `Bearer ${AUTH_TOKEN}` },
        });
        if (!resp.ok) return;
        const data = await resp.json();
        const items = Array.isArray(data.items) ? data.items : [];
        listEl.textContent = '';
        if (items.length === 0) {
          listEl.textContent = 'No deliberate memories saved yet.';
          return;
        }
        for (const item of items) {
          const row = document.createElement('div');
          row.className = 'memory-item';
          const span = document.createElement('span');
          span.className = 'memory-item-text';
          span.textContent = String(item.fact || '');
          span.title = String(item.fact || '');
          const delBtn = document.createElement('button');
          delBtn.type = 'button';
          delBtn.className = 'memory-del-btn';
          delBtn.setAttribute('aria-label', 'Delete memory');
          delBtn.textContent = '×';
          delBtn.addEventListener('click', () => this._deleteMemory(item.id));
          row.appendChild(span);
          row.appendChild(delBtn);
          listEl.appendChild(row);
        }
      } catch (_err) {}
    },

    async _addMemory() {
      const inp = document.getElementById('memory-fact-input');
      if (!inp || !AUTH_TOKEN || this._role !== 'owner') return;
      const fact = inp.value.trim();
      if (!fact) return;
      try {
        const resp = await fetch(`${BACKEND_URL}/api/v1/memory`, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            Authorization: `Bearer ${AUTH_TOKEN}`,
          },
          body: JSON.stringify({ fact, category: 'note' }),
        });
        if (!resp.ok) {
          const err = await resp.json().catch(() => ({}));
          throw new Error(err.detail || `HTTP ${resp.status}`);
        }
        inp.value = '';
        this._setSettingsStatus('Memory saved.');
        await this._hydrateMemories();
      } catch (err) {
        this._setSettingsStatus(`Could not save memory (${err.message || err})`, true);
      }
    },

    async _deleteMemory(itemId) {
      if (!itemId || !AUTH_TOKEN || this._role !== 'owner') return;
      try {
        const resp = await fetch(`${BACKEND_URL}/api/v1/memory/${encodeURIComponent(String(itemId))}`, {
          method: 'DELETE',
          headers: { Authorization: `Bearer ${AUTH_TOKEN}` },
        });
        if (resp.ok) {
          await this._hydrateMemories();
        }
      } catch (_err) {}
    },

    async _saveSettingsToBackend(closeDrawer = false) {
      const urlInput = document.getElementById('cfg-backend-url');
      if (urlInput && urlInput.value.trim()) {
        const nextBase = urlInput.value.trim().replace(/\/+$/, '');
        this._saveUiPrefs({ backendUrl: nextBase });
        if (nextBase !== BACKEND_URL) {
          BACKEND_URL = nextBase;
          WS_URL = BACKEND_URL.replace(/^http/, 'ws') + '/ws/v1/dialog';
          this._reconnectWs();
        }
      }

      const secretFieldMap = {
        'cfg-cf-api-key': 'cloudflare_api_key',
        'cfg-openai-key': 'openai_api_key',
        'cfg-openrouter-key': 'openrouter_api_key',
        'cfg-groq-key': 'groq_api_key',
        'cfg-gemini-key': 'gemini_api_key',
        'cfg-elevenlabs-key': 'elevenlabs_api_key',
        'cfg-fish-key': 'fish_api_key',
        'cfg-kitty-token': 'kitty_ai_token',
      };
      const val = (id, fallback = '') => {
        const el = document.getElementById(id);
        return el ? el.value.trim() : fallback;
      };

      const hasAnyNewSecret = Object.keys(secretFieldMap).some((id) => Boolean(val(id)));
      if (!AUTH_TOKEN || this._role !== 'owner') {
        if (hasAnyNewSecret || !closeDrawer) {
          this._setSettingsStatus('Click Owner (top-right) to unlock before saving or testing backend settings.', true);
          const authModal = document.getElementById('auth-modal');
          if (authModal) authModal.classList.add('open');
          return false;
        }
        this._setSettingsStatus(`Saved local preferences (Backend: ${BACKEND_URL}).`);
        const settingsDrawer = document.getElementById('settings-drawer');
        if (settingsDrawer) settingsDrawer.classList.remove('open');
        return false;
      }

      const payload = {
        proactive_frequency: val('cfg-proactive', 'normal'),
        user_profile: {
          name: val('cfg-user-name') || 'Owner',
          city: val('cfg-user-city'),
        },
        persona: {
          unfiltered_mode: val('cfg-unfiltered', 'true') !== 'false',
          style_notes: val('cfg-style-notes'),
          outfit: val('cfg-outfit', 'dress') || 'dress',
        },
        providers: {
          llm_provider: val('cfg-llm-provider', 'offline'),
          llm_model: val('cfg-llm-model'),
          llm_base_url: val('cfg-llm-base-url'),
          kitty_ai_url: val('cfg-kitty-url') || 'https://kitty-ai-v2.kitty-ai.workers.dev',
          cloudflare_account_id: val('cfg-cf-account-id'),
          tts_provider: val('cfg-tts-provider', 'sapi5'),
          tts_voice: val('cfg-tts-voice') || 'nova',
          tts_model: val('cfg-tts-model'),
          tts_base_url: val('cfg-tts-base-url'),
          stt_provider: val('cfg-stt-provider', 'offline'),
        },
      };
      const secrets = {};
      for (const [elId, keyName] of Object.entries(secretFieldMap)) {
        const raw = val(elId);
        if (raw) secrets[keyName] = raw;
      }
      if (Object.keys(secrets).length > 0) {
        payload.provider_secrets = secrets;
      }

      const resp = await fetch(`${BACKEND_URL}/api/v1/settings`, {
        method: 'PUT',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${AUTH_TOKEN}`,
        },
        body: JSON.stringify(payload),
      });
      if (!resp.ok) {
        throw new Error(`HTTP ${resp.status}`);
      }
      const updated = await resp.json();
      const mk = (updated.providers && updated.providers.masked_keys) || {};
      for (const [elId, keyName] of Object.entries(secretFieldMap)) {
        const el = document.getElementById(elId);
        if (el) el.value = '';
        if (el && mk[keyName]) el.placeholder = `Saved (${mk[keyName]}) · enter to replace`;
      }
      this._setSettingsStatus('Saved backend settings.');
      if (closeDrawer) {
        const settingsDrawer = document.getElementById('settings-drawer');
        if (settingsDrawer) settingsDrawer.classList.remove('open');
      }
      return true;
    },

    async _refreshKittyStatus() {
      const el = document.getElementById('kitty-auth-status');
      if (!el || !AUTH_TOKEN || this._role !== 'owner') return;
      try {
        const resp = await fetch(`${BACKEND_URL}/api/v1/kitty/status`, {
          headers: { Authorization: `Bearer ${AUTH_TOKEN}` },
        });
        if (!resp.ok) return;
        const st = await resp.json();
        if (st.connected) {
          const who = st.email ? st.email : (st.via === 'token' ? 'manual token' : 'Google');
          el.textContent = `KITTY AI: Connected (${who})`;
          el.style.color = '#7be69e';
        } else {
          el.textContent = 'KITTY AI: Not connected (click Connect KITTY AI (Google)).';
          el.style.color = '#d9a7b3';
        }
      } catch (_err) {}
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
      const bgBlurSlider = document.getElementById('cfg-bg-blur');
      const ownerBtn = document.getElementById('owner-btn');
      const authModal = document.getElementById('auth-modal');
      const authSubmit = document.getElementById('auth-submit-btn');
      const authCancel = document.getElementById('auth-cancel-btn');
      const saveSettingsBtn = document.getElementById('save-settings-btn');

      const zoomInBtn = document.getElementById('zoom-in-btn');
      const zoomOutBtn = document.getElementById('zoom-out-btn');
      const zoomResetBtn = document.getElementById('zoom-reset-btn');
      const stageEl = document.getElementById('pixi-container');

      // Zoom controls (+ / - / Reset / Mouse wheel)
      if (zoomInBtn) {
        zoomInBtn.addEventListener('click', () => {
          if (global.AvatarEngine && global.AvatarEngine.zoomIn) {
            const z = global.AvatarEngine.zoomIn(0.15);
            this._saveUiPrefs({ userZoom: z });
            this._updateZoomLabel();
          }
        });
      }
      if (zoomOutBtn) {
        zoomOutBtn.addEventListener('click', () => {
          if (global.AvatarEngine && global.AvatarEngine.zoomOut) {
            const z = global.AvatarEngine.zoomOut(0.15);
            this._saveUiPrefs({ userZoom: z });
            this._updateZoomLabel();
          }
        });
      }
      if (zoomResetBtn) {
        zoomResetBtn.addEventListener('click', () => {
          if (global.AvatarEngine && global.AvatarEngine.resetZoom) {
            const z = global.AvatarEngine.resetZoom();
            this._saveUiPrefs({ userZoom: z });
            this._updateZoomLabel();
          }
        });
      }
      if (stageEl) {
        stageEl.addEventListener(
          'wheel',
          (e) => {
            if (!global.AvatarEngine || !global.AvatarEngine.zoomIn) return;
            e.preventDefault();
            const z = e.deltaY < 0 ? global.AvatarEngine.zoomIn(0.08) : global.AvatarEngine.zoomOut(0.08);
            this._saveUiPrefs({ userZoom: z });
            this._updateZoomLabel();
          },
          { passive: false }
        );
      }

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

      // Hold-for-PTT (ignores micro-taps under 150ms; supports mouse + mobile touch)
      if (pttBtn) {
        const startPtt = () => {
          clearTimeout(this._pttTimer);
          this._pttHolding = false;
          this._pttTimer = setTimeout(() => {
            this._pttHolding = true;
            this._setMicListening(true);
          }, 150);
        };
        const releasePtt = () => {
          clearTimeout(this._pttTimer);
          if (this._pttHolding || global.AvatarEngine.getDebugState().state === 'listening') {
            this._pttHolding = false;
            this._setMicListening(false);
          }
        };
        pttBtn.addEventListener('mousedown', startPtt);
        pttBtn.addEventListener('mouseup', releasePtt);
        pttBtn.addEventListener('mouseleave', releasePtt);
        pttBtn.addEventListener('touchstart', (e) => { e.preventDefault(); startPtt(); }, { passive: false });
        pttBtn.addEventListener('touchend', (e) => { e.preventDefault(); releasePtt(); }, { passive: false });
        pttBtn.addEventListener('touchcancel', releasePtt);
      }

      // Stop / barge-in button
      if (stopBtn) {
        stopBtn.addEventListener('click', () => {
          this._activeTurnId = null;
          if (global.AudioPlayer) global.AudioPlayer.flush();
          this._sendWs({ type: 'interrupt' });
          this.setThinking(false);
          this._syncStopButton(false);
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
          if (settingsDrawer.classList.contains('open')) {
            this._setSettingsStatus('');
            this._loadModelCatalog();
            this._hydrateOwnerSettings();
            this._hydrateMemories();
          }
        });
      }
      if (closeSettings && settingsDrawer) {
        closeSettings.addEventListener('click', () => settingsDrawer.classList.remove('open'));
      }
      if (volumeSlider) {
        volumeSlider.addEventListener('input', () => {
          const clamped = Math.max(0, Math.min(100, Number(volumeSlider.value) || 0));
          volumeSlider.value = String(clamped);
          this._saveUiPrefs({ volume: clamped });
          if (global.AudioPlayer) global.AudioPlayer.setVolume(clamped);
        });
      }
      if (bgBlurSlider) {
        bgBlurSlider.addEventListener('input', () => {
          const px = Math.max(0, Math.min(40, Number(bgBlurSlider.value) || 0));
          this._saveUiPrefs({ bgBlur: px });
          document.documentElement.style.setProperty('--bg-blur', `${px}px`);
        });
      }
      const outfitSel = document.getElementById('cfg-outfit');
      if (outfitSel) {
        outfitSel.addEventListener('change', () => {
          this._saveUiPrefs({ outfit: outfitSel.value });
          if (global.AvatarEngine && typeof global.AvatarEngine.setOutfit === 'function') {
            global.AvatarEngine.setOutfit(outfitSel.value);
          }
        });
      }
      const memAddBtn = document.getElementById('memory-add-btn');
      const memInput = document.getElementById('memory-fact-input');
      if (memAddBtn) memAddBtn.addEventListener('click', () => this._addMemory());
      if (memInput) {
        memInput.addEventListener('keydown', (e) => {
          if (e.key === 'Enter') {
            e.preventDefault();
            this._addMemory();
          }
        });
      }

      if (saveSettingsBtn) {
        saveSettingsBtn.addEventListener('click', async () => {
          try {
            await this._saveSettingsToBackend(true);
          } catch (err) {
            this._setSettingsStatus(`Could not save backend settings (${err.message || err})`, true);
          }
        });
      }

      const testChatBtn = document.getElementById('test-chat-btn');
      if (testChatBtn) {
        testChatBtn.addEventListener('click', async () => {
          try {
            const saved = await this._saveSettingsToBackend(false);
            if (!saved) return;
            this._setSettingsStatus('Testing chat API...');
            const t0 = performance.now();
            const resp = await fetch(`${BACKEND_URL}/api/v1/chat/turn`, {
              method: 'POST',
              headers: {
                'Content-Type': 'application/json',
                Authorization: `Bearer ${AUTH_TOKEN}`,
              },
              body: JSON.stringify({ text: "Say a quick hi like you actually mean it.", session_id: 'settings-test' }),
            });
            if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
            const data = await resp.json();
            const ms = Math.round(performance.now() - t0);
            if (global.AvatarEngine && data.emotion) global.AvatarEngine.setEmotion(data.emotion);
            this.setSubtitle(data.reply || 'OK');
            this._setSettingsStatus(`Chat OK (${ms}ms): ${(data.reply || '').slice(0, 72)}`);
          } catch (err) {
            this._setSettingsStatus(`Chat test failed (${err.message || err})`, true);
          }
        });
      }

      const testVoiceBtn = document.getElementById('test-voice-btn');
      if (testVoiceBtn) {
        testVoiceBtn.addEventListener('click', async () => {
          try {
            const saved = await this._saveSettingsToBackend(false);
            if (!saved) return;
            this._setSettingsStatus('Synthesizing test voice...');
            const resp = await fetch(`${BACKEND_URL}/api/v1/settings/test_voice`, {
              method: 'POST',
              headers: {
                'Content-Type': 'application/json',
                Authorization: `Bearer ${AUTH_TOKEN}`,
              },
              body: JSON.stringify({
                text: "Oh really now? Don't stare at me like that unless you want trouble.",
                emotion: 'playful',
              }),
            });
            if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
            const data = await resp.json();
            this.setSubtitle(data.text || '');
            if (global.AudioPlayer && data.audio_b64) {
              global.AudioPlayer.enqueue(data.audio_b64, { emotion: 'playful', pauseAfterMs: 120 });
            }
            this._setSettingsStatus(`Voice OK (${data.provider || 'tts'} / ${data.format || 'wav'})`);
          } catch (err) {
            this._setSettingsStatus(`Voice test failed (${err.message || err})`, true);
          }
        });
      }

      const kittyLoginBtn = document.getElementById('kitty-login-btn');
      const kittyLogoutBtn = document.getElementById('kitty-logout-btn');
      if (kittyLoginBtn) {
        kittyLoginBtn.addEventListener('click', async () => {
          const kStatus = document.getElementById('kitty-auth-status');
          if (!AUTH_TOKEN || this._role !== 'owner') {
            this._setSettingsStatus('Click Owner (top-right) to unlock before connecting KITTY AI.', true);
            if (authModal) authModal.classList.add('open');
            return;
          }
          const kUrlEl = document.getElementById('cfg-kitty-url');
          const kUrl = (kUrlEl && kUrlEl.value.trim()) || 'https://kitty-ai-v2.kitty-ai.workers.dev';
          try {
            if (kStatus) kStatus.textContent = 'Opening KITTY AI Google sign-in in your browser...';
            const startResp = await fetch(`${BACKEND_URL}/api/v1/kitty/login/start`, {
              method: 'POST',
              headers: {
                'Content-Type': 'application/json',
                Authorization: `Bearer ${AUTH_TOKEN}`,
              },
              body: JSON.stringify({ kitty_ai_url: kUrl, open_browser: true }),
            });
            if (!startResp.ok) throw new Error(`HTTP ${startResp.status}`);
            const started = await startResp.json();
            if (kStatus) {
              kStatus.textContent = `Complete Google sign-in in browser... (waiting)`;
              kStatus.style.color = '#f5c26b';
            }
            const loginId = started.login_id;
            const deadline = Date.now() + 300000;
            const pollLoop = async () => {
              if (Date.now() > deadline) {
                if (kStatus) kStatus.textContent = 'KITTY AI sign-in timed out; click Connect again.';
                return;
              }
              try {
                const pResp = await fetch(`${BACKEND_URL}/api/v1/kitty/login/poll`, {
                  method: 'POST',
                  headers: {
                    'Content-Type': 'application/json',
                    Authorization: `Bearer ${AUTH_TOKEN}`,
                  },
                  body: JSON.stringify({ login_id: loginId }),
                });
                const pData = await pResp.json();
                if (pResp.ok && pData.connected) {
                  const provSel = document.getElementById('cfg-llm-provider');
                  if (provSel) provSel.value = 'kitty_ai';
                  await this._saveSettingsToBackend(false);
                  await this._refreshKittyStatus();
                  this._setSettingsStatus(`KITTY AI connected (${pData.email || 'ready'}) and selected for chat!`);
                  return;
                }
                if (pResp.status === 200 || pResp.status === 202) {
                  setTimeout(pollLoop, 2000);
                  return;
                }
                throw new Error(pData.detail || `HTTP ${pResp.status}`);
              } catch (err) {
                if (kStatus) {
                  kStatus.textContent = `KITTY AI sign-in stopped: ${err.message || err}`;
                  kStatus.style.color = '#ff7b8f';
                }
              }
            };
            setTimeout(pollLoop, 2500);
          } catch (err) {
            if (kStatus) {
              kStatus.textContent = `KITTY AI connect failed (${err.message || err})`;
              kStatus.style.color = '#ff7b8f';
            }
          }
        });
      }
      if (kittyLogoutBtn) {
        kittyLogoutBtn.addEventListener('click', async () => {
          if (!AUTH_TOKEN || this._role !== 'owner') return;
          try {
            await fetch(`${BACKEND_URL}/api/v1/kitty/logout`, {
              method: 'POST',
              headers: { Authorization: `Bearer ${AUTH_TOKEN}` },
            });
            await this._refreshKittyStatus();
          } catch (_err) {}
        });
      }

      if (ownerBtn && authModal) {
        ownerBtn.addEventListener('click', () => {
          const errEl = document.getElementById('auth-error');
          if (errEl) errEl.style.display = 'none';
          authModal.classList.add('open');
        });
      }
      if (authCancel && authModal) {
        authCancel.addEventListener('click', () => authModal.classList.remove('open'));
      }
      const authPassEl = document.getElementById('auth-passcode');
      if (authPassEl && authSubmit) {
        authPassEl.addEventListener('keydown', (e) => {
          if (e.key === 'Enter') {
            e.preventDefault();
            authSubmit.click();
          }
        });
      }
      document.addEventListener('keydown', (e) => {
        if (e.key !== 'Escape') return;
        if (authModal && authModal.classList.contains('open')) {
          authModal.classList.remove('open');
        } else if (settingsDrawer && settingsDrawer.classList.contains('open')) {
          settingsDrawer.classList.remove('open');
        }
      });
      if (authSubmit) {
        authSubmit.addEventListener('click', async () => {
          const passEl = document.getElementById('auth-passcode');
          const errEl = document.getElementById('auth-error');
          const hintEl = document.getElementById('auth-hint');
          if (!passEl) return;
          const secret = passEl.value;
          try {
            let resp = await fetch(`${BACKEND_URL}/api/v1/auth/login`, {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ role: 'owner', secret }),
            });
            // On fresh install where owner is not configured yet, initialize owner passcode automatically
            if (resp.status === 401) {
              const errData = await resp.json().catch(() => ({}));
              const detail = String(errData.detail || '').toLowerCase();
              if (detail.includes('not configured')) {
                const setupResp = await fetch(`${BACKEND_URL}/api/v1/auth/setup`, {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({ owner_passcode: secret }),
                });
                if (!setupResp.ok) {
                  const sErr = await setupResp.json().catch(() => ({}));
                  throw new Error(sErr.detail || 'Passcode setup failed (min 6 chars)');
                }
                resp = await fetch(`${BACKEND_URL}/api/v1/auth/login`, {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({ role: 'owner', secret }),
                });
              }
            }
            if (!resp.ok) throw new Error('Invalid passcode');
            const data = await resp.json();
            AUTH_TOKEN = data.token;
            this._role = data.role;
            passEl.value = '';
            if (errEl) errEl.style.display = 'none';
            if (hintEl) hintEl.style.display = 'none';
            if (ownerBtn) {
              ownerBtn.textContent = 'Owner ✓';
              ownerBtn.classList.add('active');
            }
            if (authModal) authModal.classList.remove('open');
            this._reconnectWs();
            this._hydrateOwnerSettings();
          } catch (err) {
            if (errEl) {
              errEl.textContent = err.message || 'Invalid passcode';
              errEl.style.display = 'block';
            }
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
      if (nextCfg.backendUrl || nextCfg.wsUrl || nextCfg.token) {
        this._hasBackendCfg = true;
      }
      const urlInput = document.getElementById('cfg-backend-url');
      if (urlInput) urlInput.value = BACKEND_URL;
      if (reconnect && changed && this._ws) {
        this._reconnectWs();
      }
    },

    async _ensureToken() {
      if (AUTH_TOKEN) return AUTH_TOKEN;
      try {
        const ac = global.AbortController ? new global.AbortController() : null;
        const timer = ac ? setTimeout(() => ac.abort(), 700) : null;
        const resp = await fetch(`${BACKEND_URL}/api/v1/auth/login`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ role: 'visitor' }),
          signal: ac ? ac.signal : undefined,
        });
        if (timer) clearTimeout(timer);
        if (resp.ok) {
          const data = await resp.json();
          if (data && data.token) {
            AUTH_TOKEN = data.token;
            this._role = data.role || 'visitor';
            return AUTH_TOKEN;
          }
        }
      } catch (_err) {
        // server unreachable or timeout
      }
      return null;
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
      this._syncStopButton(Boolean(on) || Boolean(global.AudioPlayer && global.AudioPlayer.isPlaying()));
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

    _reconnectWs(explicit = true) {
      if (explicit) this._hasBackendCfg = true;
      this._wsGen = (this._wsGen || 0) + 1;
      if (this._wsReconnectTimer) {
        clearTimeout(this._wsReconnectTimer);
        this._wsReconnectTimer = null;
      }
      if (this._ws) {
        const old = this._ws;
        old.onopen = null;
        old.onmessage = null;
        old.onerror = null;
        old.onclose = null;
        try { old.close(); } catch (_e) {}
        this._ws = null;
      }
      this._wsReady = false;
      this._connectWsWithBackoff(500);
    },

    async _connectWsWithBackoff(delayMs) {
      const gen = (this._wsGen = this._wsGen || 1);
      const dot = document.getElementById('status-dot');
      const label = document.getElementById('conn-label');
      const tok = this._hasBackendCfg ? await this._ensureToken() : AUTH_TOKEN;
      if (gen !== this._wsGen) return;
      const url = tok ? `${WS_URL}?token=${encodeURIComponent(tok)}` : WS_URL;

      let socket;
      try {
        socket = new WebSocket(url);
      } catch (_err) {
        if (gen !== this._wsGen) return;
        if (dot) dot.className = 'status-dot offline';
        if (label) label.textContent = 'Offline';
        if (global.AvatarEngine && !global.AvatarEngine.getDebugState().error) {
          global.AvatarEngine.setState('offline');
        }
        this._wsReconnectTimer = setTimeout(() => this._connectWsWithBackoff(Math.min(15000, delayMs * 2)), delayMs);
        return;
      }

      this._ws = socket;
      socket.onopen = () => {
        if (gen !== this._wsGen) return;
        this._wsReady = true;
        if (dot) dot.className = 'status-dot online';
        this._syncConnLabel();
        if (global.AvatarEngine) global.AvatarEngine.setState('idle');
        this._sendWs({
          type: 'hello',
          client_version: '1.0.1',
          capabilities: { audio: true, camera_consent: false, esp32: false },
        });
        this._loadModelCatalog();
      };

      socket.onmessage = (evt) => {
        if (gen !== this._wsGen) return;
        try {
          const msg = JSON.parse(evt.data);
          this._handleServerMsg(msg);
        } catch (_err) {}
      };

      socket.onclose = (ev) => {
        if (gen !== this._wsGen) return;
        this._wsReady = false;
        if (ev && ev.code === 4401) {
          AUTH_TOKEN = null;
        }
        if (dot) dot.className = 'status-dot offline';
        this._syncConnLabel();
        this._wsReconnectTimer = setTimeout(() => this._connectWsWithBackoff(Math.min(15000, delayMs * 2)), delayMs);
      };

      socket.onerror = () => {
        if (dot) dot.className = 'status-dot offline';
      };
    },

    _handleServerMsg(msg) {
      switch (msg.type) {
        case 'ready':
          this._role = msg.role || 'visitor';
          this._syncConnLabel();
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
