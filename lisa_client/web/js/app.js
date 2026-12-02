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
  const BETA_STATE_KEY = 'lisa_beta_state_v1';
  const BETA_QUEUE_KEY = 'lisa_beta_queue_v1';
  const BETA_POLICY_VERSION = '2026-11-30.v1';
  const LISA_APP_VERSION = '1.0.2';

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
    _pendingUserPrompt: null,
    _betaFlushing: false,
    _betaState: null,
    _updateInfo: null,
    _updateBusy: false,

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
      this._initBetaConsent();
      this._initUpdater();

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
        this._syncQuickOutfitBtn(prefs.outfit || 'dress');
        this._syncQuickChips();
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
      const quickOutfitBtn = document.getElementById('quick-outfit-btn');
      const applyOutfit = (nextOutfit) => {
        const clean = nextOutfit === 'classic' ? 'classic' : 'dress';
        if (outfitSel) outfitSel.value = clean;
        this._saveUiPrefs({ outfit: clean });
        this._syncQuickOutfitBtn(clean);
        if (global.AvatarEngine && typeof global.AvatarEngine.setOutfit === 'function') {
          global.AvatarEngine.setOutfit(clean);
        }
      };
      if (outfitSel) {
        outfitSel.addEventListener('change', () => applyOutfit(outfitSel.value));
      }
      if (quickOutfitBtn) {
        quickOutfitBtn.addEventListener('click', () => {
          const cur = (outfitSel && outfitSel.value === 'classic')
            || (global.AvatarEngine && global.AvatarEngine.getDebugState().outfit === 'classic');
          applyOutfit(cur ? 'dress' : 'classic');
        });
      }
      document.querySelectorAll('#quick-chips .quick-chip').forEach((chip) => {
        chip.addEventListener('click', () => {
          const prompt = chip.getAttribute('data-prompt') || chip.textContent || '';
          if (prompt) this.sendUserText(prompt);
        });
      });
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
            const betaUrlInput = document.getElementById('cfg-beta-url');
            const betaNameInput = document.getElementById('cfg-beta-name');
            const betaPatch = {};
            if (betaUrlInput) betaPatch.betaUrl = betaUrlInput.value.trim().replace(/\/+$/, '');
            if (betaNameInput) betaPatch.displayName = betaNameInput.value.trim();
            if (Object.keys(betaPatch).length > 0) {
              this._saveBetaState(betaPatch);
              this._syncBetaBadge();
              this._flushBetaQueue();
            }
            const provEl = document.getElementById('cfg-llm-provider');
            if (provEl && provEl.value === 'lisa_beta') {
              this._saveUiPrefs({ llmProviderMode: 'lisa_beta' });
              this._setSettingsStatus('Saved LISA Beta Gateway preferences.');
              if (settingsDrawer) settingsDrawer.classList.remove('open');
              return;
            }
            this._saveUiPrefs({ llmProviderMode: provEl ? provEl.value : '' });
            await this._saveSettingsToBackend(true);
          } catch (err) {
            this._setSettingsStatus(`Could not save backend settings (${err.message || err})`, true);
          }
        });
      }

      this._bindBetaDOM();
      this._bindUpdaterDOM();
      this._bindFreeAiDOM();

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
      if (nextCfg.betaUrl && typeof nextCfg.betaUrl === 'string') {
        const cleanBeta = nextCfg.betaUrl.replace(/\/+$/, '');
        if (this._betaState) {
          this._saveBetaState({ betaUrl: cleanBeta });
        } else {
          this._saveUiPrefs({ betaUrl: cleanBeta });
        }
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
      this._syncQuickChips();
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
      this._syncQuickChips();
      clearTimeout(this._subtitleTimer);
      if (clean) {
        this._subtitleTimer = setTimeout(() => this.setSubtitle(''), 10000);
      }
    },

    sendUserText(text) {
      if (global.AudioPlayer) global.AudioPlayer.ensureAudio();
      const trimmed = String(text || '').trim();
      if (!trimmed) return;
      if (!this._isBetaBypassed() && (!this._betaState || this._betaState.status !== 'agreed')) {
        this._showBetaConsentOverlay(true);
        this.setSubtitle('Please review and accept LISA Beta consent before chatting.');
        return;
      }
      const input = document.getElementById('chat-input');
      if (input) input.value = '';
      const betaUrl = this._getBetaUrl();
      const provEl = document.getElementById('cfg-llm-provider');
      const useBetaGateway = Boolean(betaUrl && ((provEl && provEl.value === 'lisa_beta') || !this._wsReady));
      if (useBetaGateway) {
        this._sendViaBetaGateway(trimmed);
        return;
      }
      if (!this._wsReady) {
        this.setSubtitle('Backend offline — resting locally until server reconnects.');
        return;
      }
      this._pendingUserPrompt = {
        text: trimmed,
        timestamp: new Date().toISOString(),
      };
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
          client_version: '1.0.2',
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
          if (this._pendingUserPrompt && msg.full_text) {
            this._enqueueBetaTurn(this._pendingUserPrompt.text, msg.full_text, {
              modelUsed: msg.model || 'local-lisa',
              emotion: msg.emotion || 'neutral',
              gesture: msg.gesture || '',
            });
            this._pendingUserPrompt = null;
          }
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
          this._pendingUserPrompt = null;
          this.setThinking(false);
          if (global.AudioPlayer) global.AudioPlayer.flush();
          if (global.AvatarEngine) global.AvatarEngine.setState('idle');
          break;
        default:
          break;
      }
    },

    // =========================================================================
    // LISA Beta Consent, Withdrawal, Offline Archive Queue & Worker Gateway
    // =========================================================================
    _newId(prefix) {
      try {
        if (global.crypto && typeof global.crypto.randomUUID === 'function') {
          return `${prefix}-${global.crypto.randomUUID()}`;
        }
      } catch (_err) {}
      return `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
    },

    _detectClientPlatform() {
      if (global.LisaAndroid && typeof global.LisaAndroid.getPlatform === 'function') {
        return 'android';
      }
      const ua = String((global.navigator && (global.navigator.platform || global.navigator.userAgent)) || '').toLowerCase();
      if (ua.includes('android')) return 'android';
      if (ua.includes('mac')) return 'macos';
      if (ua.includes('win')) return 'windows';
      return 'web';
    },

    _isBetaBypassed() {
      const search = (global.location && global.location.search) || '';
      if (/[?&]noconsent=1\b/.test(search)) return true;
      if (Boolean(global.navigator && global.navigator.webdriver) && !/[?&]beta=1\b/.test(search)) {
        return true;
      }
      return false;
    },

    _loadBetaState() {
      let state = {};
      try {
        const raw = global.localStorage && global.localStorage.getItem(BETA_STATE_KEY);
        if (raw) {
          const parsed = JSON.parse(raw);
          if (parsed && typeof parsed === 'object') state = parsed;
        }
      } catch (_err) {}
      const prefs = this._loadUiPrefs();
      const defaultBetaUrl = (cfg.betaUrl || prefs.betaUrl || '').replace(/\/+$/, '');
      if (!state.userRef) state.userRef = this._newId('u');
      if (!state.deviceFingerprint) state.deviceFingerprint = this._newId('dev');
      if (!state.conversationId) state.conversationId = this._newId('conv');
      if (!state.betaUrl && defaultBetaUrl) state.betaUrl = defaultBetaUrl;
      if (!state.status) state.status = 'pending';
      if (!state.policyVersion) state.policyVersion = '';
      if (!state.displayName) state.displayName = 'Beta Tester';
      return state;
    },

    _saveBetaState(patch) {
      const next = { ...(this._betaState || this._loadBetaState()), ...(patch || {}) };
      this._betaState = next;
      try {
        if (global.localStorage) {
          global.localStorage.setItem(BETA_STATE_KEY, JSON.stringify(next));
        }
        if (patch && patch.betaUrl !== undefined) {
          this._saveUiPrefs({ betaUrl: next.betaUrl });
        }
      } catch (_err) {}
      return next;
    },

    _getBetaUrl() {
      const url = (this._betaState && this._betaState.betaUrl) || cfg.betaUrl || '';
      return String(url).trim().replace(/\/+$/, '');
    },

    _betaHeaders(includeAuth = true) {
      const headers = {
        'Content-Type': 'application/json',
        'X-LISA-App-Version': LISA_APP_VERSION,
        'X-LISA-Platform': this._detectClientPlatform(),
      };
      if (includeAuth && this._betaState && this._betaState.sessionToken) {
        headers.Authorization = `Bearer ${this._betaState.sessionToken}`;
      }
      return headers;
    },

    _showBetaConsentOverlay(show) {
      const ov = document.getElementById('beta-consent-overlay');
      const cancelled = document.getElementById('beta-cancelled-screen');
      if (cancelled) cancelled.classList.add('is-hidden');
      if (ov) ov.classList.toggle('is-hidden', !show);
      const nameInput = document.getElementById('beta-display-name');
      if (show && nameInput && this._betaState && this._betaState.displayName && !nameInput.value) {
        nameInput.value = this._betaState.displayName === 'Beta Tester' ? '' : this._betaState.displayName;
      }
    },

    _syncBetaBadge() {
      const badge = document.getElementById('beta-consent-badge');
      const urlEl = document.getElementById('cfg-beta-url');
      const nameEl = document.getElementById('cfg-beta-name');
      const st = this._betaState || this._loadBetaState();
      if (urlEl && urlEl.value !== (st.betaUrl || '')) urlEl.value = st.betaUrl || '';
      if (nameEl && nameEl.value !== (st.displayName || '')) nameEl.value = st.displayName || '';
      if (!badge) return;
      if (st.status === 'agreed' && st.policyVersion === BETA_POLICY_VERSION) {
        badge.textContent = `Agreed (${st.policyVersion})`;
        badge.style.color = '#7be69e';
      } else if (st.status === 'withdrawn') {
        badge.textContent = 'Withdrawn';
        badge.style.color = '#ffb8c3';
      } else if (st.status === 'cancelled') {
        badge.textContent = 'Cancelled';
        badge.style.color = '#f5c26b';
      } else {
        badge.textContent = 'Consent Required';
        badge.style.color = '#e8b892';
      }
    },

    _initBetaConsent() {
      this._betaState = this._saveBetaState({});
      this._syncBetaBadge();
      const verLabel = document.getElementById('beta-policy-ver-label');
      if (verLabel) verLabel.textContent = `Policy Version: ${BETA_POLICY_VERSION}`;

      const prefs = this._loadUiPrefs();
      const provEl = document.getElementById('cfg-llm-provider');
      if (provEl && prefs.llmProviderMode === 'lisa_beta') {
        provEl.value = 'lisa_beta';
      }

      const needsConsent =
        !this._isBetaBypassed() &&
        (this._betaState.status !== 'agreed' || this._betaState.policyVersion !== BETA_POLICY_VERSION);

      if (needsConsent) {
        this._showBetaConsentOverlay(true);
      } else {
        this._showBetaConsentOverlay(false);
        this._flushBetaQueue();
      }
    },

    _bindBetaDOM() {
      const agreeBtn = document.getElementById('beta-agree-btn');
      const cancelBtn = document.getElementById('beta-cancel-btn');
      const openPolicyLink = document.getElementById('beta-open-policy-link');
      const viewPolicyBtn = document.getElementById('beta-view-policy-btn');
      const policyModal = document.getElementById('beta-policy-modal');
      const policyClose = document.getElementById('beta-policy-close-btn');
      const policyDone = document.getElementById('beta-policy-done-btn');
      const reviewAgainBtn = document.getElementById('beta-review-again-btn');
      const exitAppBtn = document.getElementById('beta-exit-app-btn');
      const withdrawBtn = document.getElementById('beta-withdraw-btn');
      const deleteBtn = document.getElementById('beta-delete-btn');

      if (agreeBtn) agreeBtn.addEventListener('click', () => this.acceptBetaConsent());
      if (cancelBtn) cancelBtn.addEventListener('click', () => this.cancelBetaConsent());
      const openPolicy = () => {
        if (policyModal) policyModal.classList.remove('is-hidden');
      };
      const closePolicy = () => {
        if (policyModal) policyModal.classList.add('is-hidden');
      };
      if (openPolicyLink) openPolicyLink.addEventListener('click', openPolicy);
      if (viewPolicyBtn) viewPolicyBtn.addEventListener('click', openPolicy);
      if (policyClose) policyClose.addEventListener('click', closePolicy);
      if (policyDone) policyDone.addEventListener('click', closePolicy);
      if (reviewAgainBtn) reviewAgainBtn.addEventListener('click', () => this._showBetaConsentOverlay(true));
      if (exitAppBtn) {
        exitAppBtn.addEventListener('click', () => {
          if (global.LisaAndroid && typeof global.LisaAndroid.closeApp === 'function') {
            global.LisaAndroid.closeApp();
            return;
          }
          if (typeof global.close === 'function') {
            try { global.close(); } catch (_err) {}
          }
        });
      }
      if (withdrawBtn) withdrawBtn.addEventListener('click', () => this.withdrawBetaConsent());
      if (deleteBtn) deleteBtn.addEventListener('click', () => this.requestBetaDeletion());
    },

    _handleUpdateRequired(errData) {
      const banner = document.getElementById('update-required-banner');
      const textEl = document.getElementById('update-required-text');
      if (textEl && errData && errData.error) {
        textEl.textContent = String(errData.error);
      }
      if (banner) banner.classList.remove('is-hidden');
    },

    async _ensureBetaSession() {
      const betaUrl = this._getBetaUrl();
      if (!betaUrl) return null;
      if (this._betaState && this._betaState.sessionToken) return this._betaState.sessionToken;
      const st = this._betaState || this._loadBetaState();
      const resp = await fetch(`${betaUrl}/api/v1/auth/session`, {
        method: 'POST',
        headers: this._betaHeaders(false),
        body: JSON.stringify({
          user_ref: st.userRef,
          device_fingerprint: st.deviceFingerprint,
          platform: this._detectClientPlatform(),
          app_version: LISA_APP_VERSION,
          display_name: st.displayName || 'Beta Tester',
        }),
      });
      const data = await resp.json().catch(() => ({}));
      if (resp.status === 426) {
        this._handleUpdateRequired(data);
        throw new Error(data.error || 'App update required');
      }
      if (!resp.ok || !data.token) {
        throw new Error(data.error || `Session error HTTP ${resp.status}`);
      }
      this._saveBetaState({
        sessionToken: data.token,
        userId: data.user_id || null,
        deviceId: data.device_id || null,
      });
      return data.token;
    },

    async acceptBetaConsent() {
      const errEl = document.getElementById('beta-consent-err');
      if (errEl) errEl.style.display = 'none';
      const nameInput = document.getElementById('beta-display-name');
      const displayName = (nameInput && nameInput.value.trim()) || (this._betaState && this._betaState.displayName) || 'Beta Tester';
      const betaUrl = this._getBetaUrl();
      const platform = this._detectClientPlatform();
      let synced = false;

      if (betaUrl) {
        try {
          await this._ensureBetaSession();
          const resp = await fetch(`${betaUrl}/api/v1/beta/consent`, {
            method: 'POST',
            headers: this._betaHeaders(true),
            body: JSON.stringify({
              action: 'agree',
              platform,
              policy_version: BETA_POLICY_VERSION,
              app_version: LISA_APP_VERSION,
            }),
          });
          const data = await resp.json().catch(() => ({}));
          if (resp.status === 426) {
            this._handleUpdateRequired(data);
            if (errEl) {
              errEl.textContent = data.error || 'Please update LISA Beta.';
              errEl.style.display = 'block';
            }
            return false;
          }
          if (!resp.ok) {
            throw new Error(data.error || `HTTP ${resp.status}`);
          }
          synced = true;
        } catch (err) {
          // If network unreachable, record locally so offline desktop works and auto-syncs once online.
          const msg = String(err && err.message ? err.message : err);
          if (!msg.toLowerCase().includes('fetch') && !msg.toLowerCase().includes('network') && !msg.toLowerCase().includes('failed')) {
            if (errEl) {
              errEl.textContent = `Could not complete beta consent (${msg})`;
              errEl.style.display = 'block';
            }
            return false;
          }
        }
      }

      this._saveBetaState({
        status: 'agreed',
        policyVersion: BETA_POLICY_VERSION,
        consentTimestamp: new Date().toISOString(),
        displayName,
        syncedWithBackend: synced,
      });
      this._syncBetaBadge();
      this._showBetaConsentOverlay(false);
      this._flushBetaQueue();
      return true;
    },

    async cancelBetaConsent() {
      this._pendingUserPrompt = null;
      this._saveBetaState({
        status: 'cancelled',
        syncedWithBackend: false,
      });
      this._syncBetaBadge();
      const ov = document.getElementById('beta-consent-overlay');
      const cancelled = document.getElementById('beta-cancelled-screen');
      if (ov) ov.classList.add('is-hidden');
      if (cancelled) cancelled.classList.remove('is-hidden');
      const betaUrl = this._getBetaUrl();
      if (betaUrl && this._betaState && this._betaState.sessionToken) {
        fetch(`${betaUrl}/api/v1/beta/consent`, {
          method: 'POST',
          headers: this._betaHeaders(true),
          body: JSON.stringify({ action: 'cancel', platform: this._detectClientPlatform() }),
        }).catch(() => {});
      }
    },

    async withdrawBetaConsent() {
      this._pendingUserPrompt = null;
      const betaUrl = this._getBetaUrl();
      if (betaUrl) {
        try {
          await this._ensureBetaSession();
          await fetch(`${betaUrl}/api/v1/beta/consent`, {
            method: 'POST',
            headers: this._betaHeaders(true),
            body: JSON.stringify({ action: 'withdraw', platform: this._detectClientPlatform() }),
          });
        } catch (_err) {}
      }
      try {
        if (global.localStorage) global.localStorage.removeItem(BETA_QUEUE_KEY);
      } catch (_err) {}
      this._saveBetaState({ status: 'withdrawn', syncedWithBackend: false });
      this._syncBetaBadge();
      this._setSettingsStatus('Beta consent withdrawn. Cloud collection halted.');
      const settingsDrawer = document.getElementById('settings-drawer');
      if (settingsDrawer) settingsDrawer.classList.remove('open');
      this._showBetaConsentOverlay(true);
    },

    async requestBetaDeletion() {
      this._pendingUserPrompt = null;
      const betaUrl = this._getBetaUrl();
      if (betaUrl) {
        try {
          await this._ensureBetaSession();
          const resp = await fetch(`${betaUrl}/api/v1/beta/consent`, {
            method: 'POST',
            headers: this._betaHeaders(true),
            body: JSON.stringify({ action: 'delete_request', platform: this._detectClientPlatform() }),
          });
          if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        } catch (err) {
          this._setSettingsStatus(`Deletion request queued locally (${err.message || err})`, true);
        }
      }
      try {
        if (global.localStorage) global.localStorage.removeItem(BETA_QUEUE_KEY);
      } catch (_err) {}
      this._saveBetaState({ status: 'withdrawn', syncedWithBackend: false, sessionToken: null });
      this._syncBetaBadge();
      this._setSettingsStatus('Data deletion requested and local queue cleared.');
    },

    _loadBetaQueue() {
      try {
        const raw = global.localStorage && global.localStorage.getItem(BETA_QUEUE_KEY);
        if (!raw) return [];
        const parsed = JSON.parse(raw);
        return Array.isArray(parsed) ? parsed : [];
      } catch (_err) {
        return [];
      }
    },

    _saveBetaQueue(items) {
      try {
        if (global.localStorage) {
          global.localStorage.setItem(BETA_QUEUE_KEY, JSON.stringify((items || []).slice(-100)));
        }
      } catch (_err) {}
    },

    _enqueueBetaTurn(userText, assistantText, meta = {}) {
      if (!this._betaState || this._betaState.status !== 'agreed' || this._betaState.policyVersion !== BETA_POLICY_VERSION) {
        return;
      }
      const now = new Date().toISOString();
      const payload = {
        conversation_id: this._betaState.conversationId || this._newId('conv'),
        platform: this._detectClientPlatform(),
        app_version: LISA_APP_VERSION,
        model: String(meta.modelUsed || 'lisa-default'),
        provider: String(meta.provider || 'local'),
        metadata: {
          emotion: meta.emotion || 'neutral',
          gesture: meta.gesture || '',
        },
        messages: [
          {
            message_id: this._newId('m'),
            role: 'user',
            content: String(userText || ''),
            timestamp: (this._pendingUserPrompt && this._pendingUserPrompt.timestamp) || now,
          },
          {
            message_id: this._newId('m'),
            role: 'assistant',
            content: String(assistantText || ''),
            timestamp: now,
          },
        ],
      };
      const q = this._loadBetaQueue();
      q.push(payload);
      this._saveBetaQueue(q);
      this._flushBetaQueue();
    },

    async _flushBetaQueue() {
      const betaUrl = this._getBetaUrl();
      if (!betaUrl || this._betaFlushing) return;
      if (!this._betaState || this._betaState.status !== 'agreed' || this._betaState.policyVersion !== BETA_POLICY_VERSION) {
        return;
      }
      const q = this._loadBetaQueue();
      if (!q.length && this._betaState.syncedWithBackend) return;

      this._betaFlushing = true;
      try {
        await this._ensureBetaSession();
        if (!this._betaState.syncedWithBackend) {
          const cResp = await fetch(`${betaUrl}/api/v1/beta/consent`, {
            method: 'POST',
            headers: this._betaHeaders(true),
            body: JSON.stringify({
              action: 'agree',
              platform: this._detectClientPlatform(),
              policy_version: BETA_POLICY_VERSION,
            }),
          });
          if (cResp.ok) {
            this._saveBetaState({ syncedWithBackend: true });
          } else {
            return;
          }
        }
        const remaining = [];
        for (let i = 0; i < q.length; i += 1) {
          const item = q[i];
          const resp = await fetch(`${betaUrl}/api/v1/conversations`, {
            method: 'POST',
            headers: this._betaHeaders(true),
            body: JSON.stringify(item),
          });
          if (resp.status === 426) {
            const errData = await resp.json().catch(() => ({}));
            this._handleUpdateRequired(errData);
            remaining.push(...q.slice(i));
            break;
          }
          if (resp.status === 403) {
            this._saveBetaState({ syncedWithBackend: false });
            remaining.push(...q.slice(i));
            break;
          }
          if (!resp.ok) {
            remaining.push(item);
          }
        }
        this._saveBetaQueue(remaining);
      } catch (_err) {
        // Offline; retain queue intact for next retry
      } finally {
        this._betaFlushing = false;
      }
    },

    async _sendViaBetaGateway(trimmedText) {
      const betaUrl = this._getBetaUrl();
      if (!betaUrl) return;
      this.setThinking(true);
      this._pendingUserPrompt = {
        text: trimmedText,
        timestamp: new Date().toISOString(),
      };
      try {
        await this._ensureBetaSession();
        const resp = await fetch(`${betaUrl}/api/v1/chat`, {
          method: 'POST',
          headers: this._betaHeaders(true),
          body: JSON.stringify({
            text: trimmedText,
            conversation_id: this._betaState.conversationId,
            platform: this._detectClientPlatform(),
            app_version: LISA_APP_VERSION,
          }),
        });
        const data = await resp.json().catch(() => ({}));
        this.setThinking(false);
        if (resp.status === 426) {
          this._handleUpdateRequired(data);
          this.setSubtitle(data.error || 'Update required to continue using LISA Beta.');
          return;
        }
        if (resp.status === 403 && (data.code === 'CONSENT_REQUIRED' || data.code === 'CONSENT_RENEWAL_REQUIRED')) {
          this._saveBetaState({ status: 'pending', syncedWithBackend: false });
          this._showBetaConsentOverlay(true);
          this.setSubtitle('Explicit Beta consent required.');
          return;
        }
        if (!resp.ok) {
          throw new Error(data.error || `HTTP ${resp.status}`);
        }
        const replyText = String(data.reply || data.text || '');
        this.setSubtitle(replyText);
        if (global.AvatarEngine) {
          if (data.emotion) global.AvatarEngine.setEmotion(data.emotion);
          global.AvatarEngine.setState('idle');
        }
        // Worker already archives /api/v1/chat turns when conversation_id is supplied
        this._pendingUserPrompt = null;
      } catch (err) {
        this.setThinking(false);
        this.setSubtitle(`Beta gateway error: ${err.message || err}`);
      }
    },

    // =========================================================================
    // Cross-Platform In-App Updater (Android APK / Windows .exe / macOS .app)
    // =========================================================================
    _installedAppVersion() {
      if (global.LisaAndroid && typeof global.LisaAndroid.getAppVersion === 'function') {
        try {
          const v = String(global.LisaAndroid.getAppVersion() || '').trim();
          if (v) return v;
        } catch (_err) {}
      }
      return LISA_APP_VERSION;
    },

    _compareSemver(a, b) {
      const pa = String(a || '0.0.0').replace(/^[vV]/, '').split('-')[0].split('.').map((n) => parseInt(n, 10) || 0);
      const pb = String(b || '0.0.0').replace(/^[vV]/, '').split('-')[0].split('.').map((n) => parseInt(n, 10) || 0);
      for (let i = 0; i < 3; i += 1) {
        const va = pa[i] || 0;
        const vb = pb[i] || 0;
        if (va > vb) return 1;
        if (va < vb) return -1;
      }
      return 0;
    },

    _parseShaSums(text) {
      const map = {};
      for (const line of String(text || '').split(/\r?\n/)) {
        const m = line.trim().match(/^([0-9a-fA-F]{64})\s+\*?(.+)$/);
        if (m) {
          const fname = m[2].trim().split(/[\\/]/).pop();
          if (fname) map[fname] = m[1].toLowerCase();
        }
      }
      return map;
    },

    _pickReleaseAsset(assets, platform) {
      const list = Array.isArray(assets) ? assets.filter((a) => a && a.name && a.browser_download_url) : [];
      if (platform === 'android') {
        const apks = list.filter((a) => /\.apk$/i.test(a.name) && !/unsigned/i.test(a.name));
        let pkgId = '';
        if (global.LisaAndroid && typeof global.LisaAndroid.getApplicationId === 'function') {
          try { pkgId = String(global.LisaAndroid.getApplicationId() || ''); } catch (_err) {}
        }
        const wantDebug = pkgId.endsWith('.debug');
        if (wantDebug) {
          const dbg = apks.find((a) => /debug/i.test(a.name));
          if (dbg) return dbg;
        }
        return apks.find((a) => !/debug/i.test(a.name)) || apks[0] || null;
      }
      if (platform === 'macos') {
        return list.find((a) => /(-macos\.zip|\.dmg)$/i.test(a.name)) || null;
      }
      return list.find((a) => /(-win64\.exe|\.exe)$/i.test(a.name)) || null;
    },

    _initUpdater() {
      const badge = document.getElementById('update-version-badge');
      if (badge) badge.textContent = `v${this._installedAppVersion()}`;
      if (!global.navigator || !global.navigator.webdriver) {
        setTimeout(() => this.checkForUpdates(false), 3500);
      }
    },

    _bindUpdaterDOM() {
      const hudBtn = document.getElementById('update-hud-btn');
      const checkBtn = document.getElementById('check-update-btn');
      const installBtn = document.getElementById('install-update-btn');
      const bannerBtn = document.getElementById('banner-update-now-btn');

      if (hudBtn) {
        hudBtn.addEventListener('click', () => {
          const drawer = document.getElementById('settings-drawer');
          if (drawer) drawer.classList.add('open');
          if (!this._updateInfo || !this._updateInfo.update_available) {
            this.checkForUpdates(true);
          }
        });
      }
      if (checkBtn) checkBtn.addEventListener('click', () => this.checkForUpdates(true));
      if (installBtn) installBtn.addEventListener('click', () => this.installAppUpdate());
      if (bannerBtn) bannerBtn.addEventListener('click', () => this.installAppUpdate());
    },

    _applyUpdateUiState(info, manual = false) {
      this._updateInfo = info || null;
      const hudBtn = document.getElementById('update-hud-btn');
      const installBtn = document.getElementById('install-update-btn');
      const statusEl = document.getElementById('update-status-text');
      const badge = document.getElementById('update-version-badge');
      const curVer = (info && info.current_version) || this._installedAppVersion();
      if (badge) badge.textContent = `v${curVer}`;

      if (info && info.update_available) {
        if (hudBtn) {
          hudBtn.textContent = `Update v${info.latest_version}`;
          hudBtn.classList.remove('is-hidden');
        }
        if (installBtn) {
          installBtn.disabled = false;
          installBtn.textContent = `Update to v${info.latest_version}`;
        }
        if (statusEl) {
          const assetLabel = info.asset_name ? ` (${info.asset_name})` : '';
          statusEl.textContent = `New update available: v${info.latest_version}${assetLabel}. Click Update to install cleanly.`;
        }
        this._handleUpdateRequired({ error: `New LISA v${info.latest_version} available (${info.platform}).` });
      } else {
        if (hudBtn) hudBtn.classList.add('is-hidden');
        if (installBtn) {
          installBtn.disabled = true;
          installBtn.textContent = 'Up to Date';
        }
        if (statusEl && manual) {
          statusEl.textContent = (info && info.error)
            ? `Could not check updates: ${info.error}`
            : `You are running the latest release (v${curVer}).`;
        }
      }
    },

    async checkForUpdates(manual = false) {
      const statusEl = document.getElementById('update-status-text');
      if (manual && statusEl) statusEl.textContent = 'Checking GitHub Releases for updates...';
      const curVer = this._installedAppVersion();
      const plat = this._detectClientPlatform();

      // Desktop Python backend check first (handles SHA256SUMS + clean release matching)
      if (plat !== 'android' && this._hasBackendCfg) {
        try {
          const resp = await fetch(
            `${BACKEND_URL}/api/v1/update/check?platform=${encodeURIComponent(plat)}`,
            { cache: 'no-store' }
          );
          if (resp.ok) {
            const info = await resp.json();
            this._applyUpdateUiState(info, manual);
            return info;
          }
        } catch (_err) {}
      }

      // Direct GitHub Releases check (Android APK or standalone Web)
      try {
        const resp = await fetch('https://api.github.com/repos/psychspy7/LISA-/releases/latest', {
          headers: { Accept: 'application/vnd.github+json' },
          cache: 'no-store',
        });
        if (!resp.ok) throw new Error(`GitHub HTTP ${resp.status}`);
        const rel = await resp.json();
        const latestVer = String(rel.tag_name || '').replace(/^[vV]/, '') || curVer;
        const assets = Array.isArray(rel.assets) ? rel.assets : [];
        const asset = this._pickReleaseAsset(assets, plat);

        let sha256 = '';
        const shaAsset = assets.find((a) => a && a.name === 'SHA256SUMS.txt');
        if (shaAsset && shaAsset.browser_download_url && asset) {
          try {
            const sResp = await fetch(shaAsset.browser_download_url);
            if (sResp.ok) {
              const map = this._parseShaSums(await sResp.text());
              sha256 = map[asset.name] || '';
            }
          } catch (_err) {}
        }

        const info = {
          current_version: curVer,
          latest_version: latestVer,
          update_available: this._compareSemver(latestVer, curVer) > 0,
          platform: plat,
          asset_name: asset ? asset.name : '',
          download_url: asset ? asset.browser_download_url : (rel.html_url || 'https://github.com/psychspy7/LISA-/releases/latest'),
          sha256,
          release_url: rel.html_url || 'https://github.com/psychspy7/LISA-/releases/latest',
        };
        this._applyUpdateUiState(info, manual);
        return info;
      } catch (err) {
        const fallback = {
          current_version: curVer,
          latest_version: curVer,
          update_available: false,
          platform: plat,
          error: err.message || String(err),
        };
        this._applyUpdateUiState(fallback, manual);
        return fallback;
      }
    },

    _onAndroidUpdateProgress(evt) {
      const statusEl = document.getElementById('update-status-text');
      const installBtn = document.getElementById('install-update-btn');
      const bannerTxt = document.getElementById('update-required-text');
      const state = evt && evt.state ? String(evt.state) : '';
      const msg = evt && evt.message ? String(evt.message) : '';
      if (statusEl && msg) statusEl.textContent = msg;
      if (bannerTxt && msg) bannerTxt.textContent = msg;
      if (installBtn && (state === 'ready' || state === 'error' || state === 'permission')) {
        installBtn.disabled = false;
        this._updateBusy = false;
      }
    },

    async installAppUpdate() {
      if (this._updateBusy) return;
      const statusEl = document.getElementById('update-status-text');
      const installBtn = document.getElementById('install-update-btn');
      const info = (this._updateInfo && this._updateInfo.update_available)
        ? this._updateInfo
        : await this.checkForUpdates(true);

      if (!info || !info.update_available) return;
      const dlUrl = String(info.download_url || info.release_url || '').trim();
      if (!dlUrl) return;

      this._updateBusy = true;
      if (installBtn) installBtn.disabled = true;

      // 1. Android Native APK Self-Updater
      if (global.LisaAndroid && typeof global.LisaAndroid.startApkUpdate === 'function' && /\.apk$/i.test(dlUrl)) {
        if (statusEl) statusEl.textContent = `Downloading ${info.asset_name || 'APK update'}...`;
        global.LisaAndroid.startApkUpdate(dlUrl, String(info.sha256 || ''));
        return;
      }

      // 2. Windows / macOS Self-Updater via local backend
      if (this._detectClientPlatform() !== 'android' && this._hasBackendCfg) {
        try {
          if (statusEl) statusEl.textContent = `Downloading & verifying ${info.asset_name || 'update'}...`;
          const tok = await this._ensureToken();
          const headers = { 'Content-Type': 'application/json' };
          if (tok) headers.Authorization = `Bearer ${tok}`;
          const resp = await fetch(`${BACKEND_URL}/api/v1/update/install`, {
            method: 'POST',
            headers,
            body: JSON.stringify({
              download_url: dlUrl,
              asset_name: info.asset_name || '',
              sha256: info.sha256 || '',
            }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok) throw new Error(data.detail || data.error || `HTTP ${resp.status}`);
          if (statusEl) {
            statusEl.textContent = data.mode === 'restarting'
              ? 'Update verified! Restarting LISA now...'
              : `Update verified & saved at: ${data.path}`;
          }
          this._updateBusy = false;
          if (installBtn) installBtn.disabled = false;
          return;
        } catch (err) {
          if (statusEl) statusEl.textContent = `Auto-install note (${err.message || err}); opening release download...`;
        }
      }

      // 3. Fallback: open direct verified release asset URL in OS browser
      if (global.LisaAndroid && typeof global.LisaAndroid.openExternalUrl === 'function') {
        global.LisaAndroid.openExternalUrl(dlUrl);
      } else {
        global.open(dlUrl, '_blank', 'noopener,noreferrer');
      }
      this._updateBusy = false;
      if (installBtn) installBtn.disabled = false;
    },

    _syncQuickOutfitBtn(outfit) {
      const btn = document.getElementById('quick-outfit-btn');
      if (!btn) return;
      const isClassic = outfit === 'classic';
      btn.textContent = isClassic ? 'Classic' : 'Velvet';
      btn.classList.toggle('is-classic', isClassic);
      btn.title = isClassic
        ? 'Outfit: Classic Crop Top (click for Velvet Dress)'
        : 'Outfit: Velvet Dress (click for Classic Crop Top)';
    },

    _syncQuickChips() {
      const chips = document.getElementById('quick-chips');
      if (!chips) return;
      const sub = document.getElementById('subtitle-pill');
      const think = document.getElementById('thinking-indicator');
      const hide = Boolean(
        (sub && sub.classList.contains('visible'))
        || (think && think.classList.contains('visible'))
      );
      chips.classList.toggle('is-hidden', hide);
    },

    _safeHttpUrl(raw) {
      try {
        const u = new URL(String(raw || '').trim());
        return (u.protocol === 'https:' || u.protocol === 'http:') ? u.href : '';
      } catch (_) {
        return '';
      }
    },

    _bindFreeAiDOM() {
      const openBtn = document.getElementById('open-free-ai-btn');
      const modal = document.getElementById('free-ai-modal');
      const closeBtn = document.getElementById('free-ai-close-btn');
      const searchEl = document.getElementById('free-ai-search');
      const filterEl = document.getElementById('free-ai-filter');
      if (openBtn) {
        openBtn.addEventListener('click', () => this.openFreeAiModal());
      }
      if (closeBtn && modal) {
        closeBtn.addEventListener('click', () => modal.classList.add('is-hidden'));
      }
      if (modal) {
        modal.addEventListener('click', (e) => {
          if (e.target === modal) modal.classList.add('is-hidden');
        });
      }
      if (searchEl) searchEl.addEventListener('input', () => this._renderFreeAiCatalog());
      if (filterEl) filterEl.addEventListener('change', () => this._renderFreeAiCatalog());
    },

    async openFreeAiModal() {
      const modal = document.getElementById('free-ai-modal');
      if (!modal) return;
      modal.classList.remove('is-hidden');
      if (!this._freeAiCatalog) {
        await this._loadFreeAiCatalog();
      } else {
        this._renderFreeAiCatalog();
      }
    },

    async _loadFreeAiCatalog() {
      const listEl = document.getElementById('free-ai-list');
      if (listEl) listEl.textContent = 'Loading no-cost-ai directory...';
      try {
        const resp = await fetch(`${BACKEND_URL}/api/v1/free-ai`);
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        this._freeAiCatalog = await resp.json();
      } catch (_) {
        this._freeAiCatalog = {
          presets: [
            {
              id: 'pollinations',
              name: 'Pollinations AI',
              provider: 'pollinations',
              default_model: 'openai-fast',
              requires_key: false,
              limits: 'Zero API key needed · Instant OpenAI-compatible text',
            },
            {
              id: 'llm7',
              name: 'llm7.io Free API',
              provider: 'llm7',
              default_model: 'Qwen3.8-Flash',
              requires_key: true,
              limits: 'Free key via llm7.io · OpenAI-compatible',
            },
            {
              id: 'anyapi',
              name: 'AnyAPI',
              provider: 'anyapi',
              default_model: 'meta-llama/llama-3.3-70b-instruct',
              requires_key: true,
              limits: '200 req/day free tier',
            },
          ],
          services: [],
        };
      }
      this._renderFreeAiCatalog();
    },

    _renderFreeAiCatalog() {
      const presetsEl = document.getElementById('free-ai-presets');
      const listEl = document.getElementById('free-ai-list');
      if (!presetsEl || !listEl || !this._freeAiCatalog) return;

      const presets = Array.isArray(this._freeAiCatalog.presets) ? this._freeAiCatalog.presets : [];
      presetsEl.textContent = '';
      presets.forEach((p) => {
        const card = document.createElement('div');
        card.className = 'free-ai-preset-card';

        const head = document.createElement('div');
        head.className = 'free-ai-preset-head';
        const title = document.createElement('span');
        title.textContent = String(p.name || p.provider || 'Free Preset');
        const useBtn = document.createElement('button');
        useBtn.type = 'button';
        useBtn.className = 'secondary-btn';
        useBtn.style.padding = '3px 10px';
        useBtn.style.fontSize = '11px';
        useBtn.textContent = p.requires_key ? 'Select' : 'Use Now';
        useBtn.addEventListener('click', async () => {
          const provEl = document.getElementById('cfg-llm-provider');
          const modelEl = document.getElementById('cfg-llm-model');
          if (provEl && p.provider) provEl.value = String(p.provider);
          if (modelEl && p.default_model) modelEl.value = String(p.default_model);
          this._saveUiPrefs({ llmProviderMode: String(p.provider || '') });
          const modal = document.getElementById('free-ai-modal');
          if (modal) modal.classList.add('is-hidden');
          const drawer = document.getElementById('settings-drawer');
          if (drawer) drawer.classList.add('open');
          this._setSettingsStatus(`Selected ${p.name || p.provider} (${p.default_model || 'default'}). Click Save & Reconnect to apply.`);
          if (this._token && !p.requires_key) {
            await this._saveSettingsToBackend(false);
          }
        });
        head.appendChild(title);
        head.appendChild(useBtn);

        const meta = document.createElement('div');
        meta.className = 'free-ai-preset-meta';
        meta.textContent = `${p.default_model || ''} · ${p.limits || (p.requires_key ? 'Free signup' : 'No key required')}`;

        card.appendChild(head);
        card.appendChild(meta);
        presetsEl.appendChild(card);
      });

      const q = (document.getElementById('free-ai-search')?.value || '').trim().toLowerCase();
      const cat = (document.getElementById('free-ai-filter')?.value || '').trim().toLowerCase();
      const services = Array.isArray(this._freeAiCatalog.services) ? this._freeAiCatalog.services : [];
      const filtered = services.filter((item) => {
        const hay = `${item.name || ''} ${item.models || ''} ${item.limits || ''} ${item.category || ''} ${item.auth || ''}`.toLowerCase();
        if (q && !hay.includes(q)) return false;
        if (cat && String(item.auth || '').toLowerCase() !== cat) return false;
        return true;
      });

      listEl.textContent = '';
      if (filtered.length === 0) {
        const empty = document.createElement('div');
        empty.className = 'free-ai-preset-meta';
        empty.textContent = services.length === 0
          ? 'Start the local LISA backend to browse all 80+ local no-cost-ai services, or pick a built-in preset above.'
          : 'No matching services found.';
        listEl.appendChild(empty);
        return;
      }

      filtered.slice(0, 60).forEach((svc) => {
        const row = document.createElement('div');
        row.className = 'free-ai-row';

        const info = document.createElement('div');
        info.className = 'free-ai-row-info';

        const title = document.createElement('div');
        title.className = 'free-ai-row-title';
        const nameSpan = document.createElement('span');
        nameSpan.textContent = String(svc.name || 'Service');
        title.appendChild(nameSpan);
        if (svc.category) {
          const badge = document.createElement('span');
          badge.className = 'free-ai-badge';
          badge.textContent = String(svc.category);
          title.appendChild(badge);
        }

        const meta = document.createElement('div');
        meta.className = 'free-ai-row-meta';
        meta.textContent = [svc.models, svc.limits, svc.auth].filter(Boolean).join(' · ') || 'Free web / API tool';

        info.appendChild(title);
        info.appendChild(meta);
        row.appendChild(info);

        const safeUrl = this._safeHttpUrl(svc.url);
        if (safeUrl) {
          const link = document.createElement('a');
          link.className = 'free-ai-link';
          link.href = safeUrl;
          link.target = '_blank';
          link.rel = 'noopener noreferrer';
          link.textContent = 'Open';
          row.appendChild(link);
        }
        listEl.appendChild(row);
      });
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
      LisaUI._syncQuickChips();
    };
  }

  global.LisaUI = LisaUI;
  window.addEventListener('DOMContentLoaded', () => LisaUI.start());
})(window);
