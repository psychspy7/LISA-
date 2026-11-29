/**
 * LISA Articulated 2D PixiJS Puppet Engine
 *
 * Implements the AvatarEngine JS Contract:
 *   init(containerEl, manifestUrl)
 *   setState(state)
 *   setEmotion(emotionKey)
 *   triggerGesture(gestureKey)
 *   setMouthMetrics(openY, formX)
 *   setPointerGaze(normX, normY)
 *   getDebugState()
 */
(function (global) {
  'use strict';

  const VALID_STATES = new Set(['idle', 'listening', 'thinking', 'speaking', 'offline']);
  const VALID_GESTURES = new Set([
    'none', 'explain', 'open_hands', 'wave', 'shy', 'think', 'celebrate', 'point_playful',
  ]);
  const EMOTION_TO_PRESET = {
    neutral: 'neutral',
    happy: 'happy',
    smile: 'happy',
    warm_caring: 'happy',
    caring: 'happy',
    relieved: 'happy',
    curious: 'happy',
    laughing: 'laughing',
    laugh: 'laughing',
    tsundere: 'tsundere',
    playful: 'tsundere',
    casual_cheeky: 'tsundere',
    cold: 'tsundere',
    mumbling: 'tsundere',
    flustered: 'flustered',
    shy: 'flustered',
    embarrassed: 'flustered',
    jealous: 'jealous',
    angry: 'angry',
    frustrated: 'angry',
    sad: 'sad',
    worried: 'sad',
    heartbroken: 'sad',
    tearful: 'sad',
    disappointed: 'sad',
    anxious: 'sad',
    scared: 'sad',
    fear: 'sad',
    surprised: 'surprised',
    surprise: 'surprised',
    whisper: 'whisper',
  };

  const PRESET_VISUALS = {
    neutral:   { expr: null,           blush: 0.10, tint: 0xffffff, tiltBias: 0.0,  zoomBias: 0.00 },
    happy:     { expr: 'warm_smile',   blush: 0.32, tint: 0xffffff, tiltBias: 2.2,  zoomBias: 0.00 },
    laughing:  { expr: 'laugh',        blush: 0.50, tint: 0xffffff, tiltBias: 3.0,  zoomBias: 0.00 },
    tsundere:  { expr: 'playful_wink', blush: 0.45, tint: 0xffffff, tiltBias: -5.5, zoomBias: 0.00 },
    flustered: { expr: 'warm_smile',   blush: 0.96, tint: 0xffdcdc, tiltBias: 5.0,  zoomBias: 0.03 },
    jealous:   { expr: 'serious',      blush: 0.35, tint: 0xffeef2, tiltBias: -3.2, zoomBias: 0.00 },
    angry:     { expr: 'angry',        blush: 0.22, tint: 0xffd0d0, tiltBias: -2.0, zoomBias: 0.00 },
    sad:       { expr: 'sad_worried',  blush: 0.18, tint: 0xdde4ff, tiltBias: -4.2, zoomBias: 0.00 },
    surprised: { expr: 'surprised',    blush: 0.35, tint: 0xffffff, tiltBias: 2.0,  zoomBias: 0.02 },
    whisper:   { expr: 'warm_smile',   blush: 0.55, tint: 0xffeaea, tiltBias: 4.0,  zoomBias: 0.08 },
  };

  const GESTURE_POSES = {
    none:          { armL: 0.00,  handL: 0.00,  armR: 0.00,  handR: 0.00,  lx: 0, ly: 0, rx: 0, ry: 0, bob: 0.0 },
    explain:       { armL: -0.16, handL: -0.24, armR: 0.24,  handR: 0.30,  lx: 0, ly: 0, rx: 0, ry: 0, bob: -2.0 },
    open_hands:    { armL: -0.26, handL: -0.20, armR: 0.26,  handR: 0.20,  lx: 0, ly: 0, rx: 0, ry: 0, bob: -1.5 },
    wave:          { armL: -0.06, handL: -0.08, armR: 0.42,  handR: 0.46,  lx: 0, ly: 0, rx: 0, ry: 0, bob: -3.5 },
    shy:           { armL: 0.08,  handL: 0.24,  armR: -0.08, handR: -0.24, lx: 0, ly: 0, rx: 0, ry: 0, bob: 1.5 },
    think:         { armL: -0.05, handL: 0.06,  armR: 0.22,  handR: 0.36,  lx: 0, ly: 0, rx: 0, ry: 0, bob: -1.0 },
    celebrate:     { armL: -0.40, handL: -0.32, armR: 0.40,  handR: 0.32,  lx: 0, ly: 0, rx: 0, ry: 0, bob: -4.5 },
    point_playful: { armL: -0.08, handL: 0.08,  armR: 0.34,  handR: 0.28,  lx: 0, ly: 0, rx: 0, ry: 0, bob: -2.0 },
  };

  function clamp(v, lo, hi, fallback) {
    const n = Number(v);
    if (!Number.isFinite(n)) return fallback;
    return Math.max(lo, Math.min(hi, n));
  }

  function resolveMaxTextureSize() {
    const mem = Number(global.navigator && global.navigator.deviceMemory);
    if (Number.isFinite(mem) && mem > 0) {
      if (mem <= 2) return 2048;
      if (mem <= 4) return 4096;
    }
    return 8192;
  }

  function resolveEmotionEntry(raw) {
    if (typeof raw !== 'string') return { preset: 'neutral', normalized: 'neutral' };
    const cleaned = raw.trim().toLowerCase().replace(/^[\[\(\{\s]+|[\]\)\}\s]+$/g, '').replace(/[-\s:/]+/g, '_');
    if (!cleaned) return { preset: 'neutral', normalized: 'neutral' };
    if (PRESET_VISUALS[cleaned]) return { preset: cleaned, normalized: cleaned };
    if (EMOTION_TO_PRESET[cleaned]) return { preset: EMOTION_TO_PRESET[cleaned], normalized: cleaned };
    // Strip register prefixes like casual_happy, intimate_flustered, serious_cold
    for (const prefix of ['polite_', 'casual_', 'serious_', 'intimate_', 'whisper_']) {
      if (cleaned.startsWith(prefix)) {
        const sub = cleaned.slice(prefix.length);
        if (prefix === 'whisper_') return { preset: 'whisper', normalized: cleaned };
        if (PRESET_VISUALS[sub]) return { preset: PRESET_VISUALS[sub] ? sub : 'neutral', normalized: cleaned };
        if (EMOTION_TO_PRESET[sub]) return { preset: EMOTION_TO_PRESET[sub], normalized: cleaned };
      }
    }
    return { preset: 'neutral', normalized: 'neutral' };
  }

  function normalizePresetKey(raw) {
    return resolveEmotionEntry(raw).preset;
  }

  const AvatarEngine = {
    _app: null,
    _container: null,
    _cameraLayer: null,
    _bgLayer: null,
    _rigRoot: null,
    _parts: {},
    _expressions: {},
    _manifest: null,
    _baseUrl: '',
    _spritesReady: false,

    _state: 'idle',
    _emotion: 'neutral',
    _preset: 'neutral',
    _gesture: 'none',
    _zoom: 1.0,
    _targetZoom: 1.0,
    _camFocusY: 0.0,
    _targetCamFocusY: 0.0,
    _blinkPhase: 0.0,
    _blinkElapsed: 0.0,
    _mouthOpen: 0.0,
    _mouthForm: 0.0,
    _gazeX: 0.0,
    _gazeY: 0.0,
    _smoothGazeX: 0.0,
    _smoothGazeY: 0.0,
    _headTilt: 0.0,
    _targetHeadTilt: 0.0,
    _frameCount: 0,
    _maxTextureSize: resolveMaxTextureSize(),
    _error: false,
    _fallback: false,

    _armCurr: { armL: 0, handL: 0, armR: 0, handR: 0, lx: 0, ly: 0, rx: 0, ry: 0, bob: 0 },
    _dynamicMouthGfx: null,
    _activeExprName: null,

    async init(containerEl, manifestUrl) {
      this._maxTextureSize = resolveMaxTextureSize();
      this._container = containerEl || document.getElementById('pixi-container') || document.body;

      // Reject missing/empty manifest cleanly with explicit error/fallback state
      if (typeof manifestUrl !== 'string' || !manifestUrl.trim()) {
        this._error = 'Empty rig manifest URL';
        this._fallback = true;
        this._state = 'offline';
        return false;
      }

      const cleanUrl = manifestUrl.trim();
      const idx = cleanUrl.lastIndexOf('/');
      this._baseUrl = idx >= 0 ? cleanUrl.slice(0, idx + 1) : '';

      let manifest;
      try {
        const resp = await fetch(cleanUrl, { cache: 'no-store' });
        if (!resp.ok) {
          throw new Error(`HTTP ${resp.status} loading ${cleanUrl}`);
        }
        manifest = await resp.json();
        if (!manifest || typeof manifest !== 'object' || !manifest.parts || !manifest.parts.head) {
          throw new Error('Malformed rig manifest JSON');
        }
      } catch (err) {
        this._error = String(err);
        this._fallback = true;
        this._state = 'offline';
        return false;
      }

      this._manifest = manifest;
      this._error = false;
      this._fallback = false;
      if (this._state === 'offline') {
        this._state = 'idle';
      }

      if (!this._app && global.PIXI) {
        // Detect software WebGL (SwiftShader in CI/headless) to keep HP 15s / headless FPS fast (>= 30fps)
        let isSoftwareGL = false;
        try {
          const testCanvas = document.createElement('canvas');
          const gl = testCanvas.getContext('webgl') || testCanvas.getContext('experimental-webgl');
          if (gl) {
            const dbg = gl.getExtension('WEBGL_debug_renderer_info');
            const ren = dbg ? String(gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL) || '') : '';
            if (/swiftshader|llvmpipe|software/i.test(ren)) {
              isSoftwareGL = true;
            }
          }
        } catch (_e) {}

        this._isSoftwareGL = isSoftwareGL;
        this._app = new global.PIXI.Application({
          width: this._container.clientWidth || 1440,
          height: this._container.clientHeight || 900,
          backgroundAlpha: 0,
          forceCanvas: this._isSoftwareGL,
          antialias: !isSoftwareGL,
          roundPixels: this._isSoftwareGL,
          autoDensity: true,
          powerPreference: 'high-performance',
          resolution: isSoftwareGL ? 0.55 : 1,
        });
        this._container.innerHTML = '';
        this._container.appendChild(this._app.view);

        this._bgLayer = new global.PIXI.Container();
        this._cameraLayer = new global.PIXI.Container();
        this._rigRoot = new global.PIXI.Container();
        this._cameraLayer.addChild(this._rigRoot);
        this._app.stage.addChild(this._bgLayer);
        this._app.stage.addChild(this._cameraLayer);

        if (!this._isSoftwareGL) {
          this._drawAmbience();
        }
        this._app.ticker.add((delta) => this._tick(delta));
        window.addEventListener('resize', () => {
          if (this._app && this._container) {
            this._app.renderer.resize(this._container.clientWidth || 1440, this._container.clientHeight || 900);
          }
          this._layoutAmbience();
          this._layoutCamera();
        });
      }

      await this._loadRigTextures(manifest);
      this._layoutCamera();
      return true;
    },

    _drawAmbience() {
      if (!this._app || !this._bgLayer || !global.PIXI) return;
      this._bgLayer.removeChildren();
      // Bake radial dark #08060a + subtle #6b1028 burgundy ambience onto one tiny 256x256 GPU texture
      const c = document.createElement('canvas');
      c.width = 256;
      c.height = 256;
      const ctx = c.getContext('2d');
      ctx.fillStyle = '#08060a';
      ctx.fillRect(0, 0, 256, 256);
      const grad = ctx.createRadialGradient(128, 118, 8, 128, 118, 128);
      grad.addColorStop(0.0, 'rgba(107, 16, 40, 0.52)');
      grad.addColorStop(0.5, 'rgba(64, 10, 28, 0.24)');
      grad.addColorStop(1.0, 'rgba(8, 6, 10, 0.0)');
      ctx.fillStyle = grad;
      ctx.fillRect(0, 0, 256, 256);

      const sp = new global.PIXI.Sprite(global.PIXI.Texture.from(c));
      this._bgSprite = sp;
      this._bgLayer.addChild(sp);
      this._layoutAmbience();
    },

    _layoutAmbience() {
      if (!this._app || !this._bgSprite) return;
      this._bgSprite.width = this._app.screen.width || 1440;
      this._bgSprite.height = this._app.screen.height || 900;
    },

    async _loadSprite(relPath) {
      const url = this._baseUrl + relPath;
      const tex = await global.PIXI.Assets.load(url);
      // Respect GPU maxTextureSize budget for low-VRAM devices
      if (tex && tex.baseTexture && (tex.baseTexture.width > this._maxTextureSize || tex.baseTexture.height > this._maxTextureSize)) {
        tex.baseTexture.scaleMode = global.PIXI.SCALE_MODES.LINEAR;
      }
      return tex;
    },

    async _loadRigTextures(manifest) {
      if (!this._rigRoot || !global.PIXI) return;
      this._rigRoot.removeChildren();
      this._parts = {};
      this._expressions = {};
      this._spritesReady = false;

      const P = manifest.parts;
      const makeSprite = async (meta) => {
        const tex = await this._loadSprite(meta.file);
        const sp = new global.PIXI.Sprite(tex);
        sp.pivot.set(meta.pivotX || 0, meta.pivotY || 0);
        sp.position.set(meta.x || 0, meta.y || 0);
        sp.__baseX = meta.x || 0;
        sp.__baseY = meta.y || 0;
        return sp;
      };

      const order = ['hair_back', 'thighs', 'skirt', 'torso', 'arm_left', 'hand_left', 'arm_right', 'hand_right', 'neck', 'head'];
      const makeEntryList = order.filter((k) => Boolean(P[k])).map(async (key) => [key, await makeSprite(P[key])]);
      const loadedCore = await Promise.all(makeEntryList);
      for (const [key, sp] of loadedCore) {
        this._parts[key] = sp;
        this._rigRoot.addChild(sp);
      }

      // Hierarchical head group for crisp head tilt & attached facial features
      const headGroup = new global.PIXI.Container();
      const headMeta = P.head;
      headGroup.pivot.set(headMeta.x, headMeta.y);
      headGroup.position.set(headMeta.x, headMeta.y);
      headGroup.__baseX = headMeta.x;
      headGroup.__baseY = headMeta.y;
      this._rigRoot.removeChild(this._parts.head);

      // Attach ears & live irises in parallel
      const attachKeys = ['ear_left', 'ear_right', 'eye_left', 'eye_right', 'blush', 'eyelid_left', 'eyelid_right'].filter((k) => Boolean(P[k]));
      const loadedHead = await Promise.all(attachKeys.map(async (k) => [k, await makeSprite(P[k])]));
      const headMap = Object.fromEntries(loadedHead);
      for (const k of ['ear_left', 'ear_right']) {
        if (headMap[k]) {
          this._parts[k] = headMap[k];
          headGroup.addChild(headMap[k]);
        }
      }
      headGroup.addChild(this._parts.head);
      for (const k of ['eye_left', 'eye_right']) {
        if (headMap[k]) {
          this._parts[k] = headMap[k];
          headGroup.addChild(headMap[k]);
        }
      }

      // Load expression overlays in parallel
      if (manifest.expressions) {
        const exprPairs = await Promise.all(
          Object.entries(manifest.expressions).map(async ([ename, emeta]) => [ename, await makeSprite(emeta)])
        );
        for (const [ename, esp] of exprPairs) {
          esp.alpha = 0;
          esp.visible = false;
          this._expressions[ename] = esp;
          headGroup.addChild(esp);
        }
      }

      if (headMap.blush) {
        headMap.blush.alpha = 0.10;
        this._parts.blush = headMap.blush;
        headGroup.addChild(headMap.blush);
      }
      for (const lidKey of ['eyelid_left', 'eyelid_right']) {
        if (headMap[lidKey]) {
          headMap[lidKey].scale.y = 0.0;
          headMap[lidKey].alpha = 0.0;
          this._parts[lidKey] = headMap[lidKey];
          headGroup.addChild(headMap[lidKey]);
        }
      }

      // Dynamic animated mouth aperture graphic (lip-sync, no opaque skin patch seam)
      if (P.mouth) {
        const mTexOpen = await this._loadSprite(P.mouth.open_file);
        const mOpen = new global.PIXI.Sprite(mTexOpen);
        mOpen.pivot.set(P.mouth.pivotX, P.mouth.pivotY);
        mOpen.position.set(P.mouth.x, P.mouth.y);
        mOpen.__baseX = P.mouth.x;
        mOpen.__baseY = P.mouth.y;
        mOpen.alpha = 0;
        mOpen.visible = false;
        mOpen.renderable = false;
        this._parts.mouth_open = mOpen;
        headGroup.addChild(mOpen);

        const lm = manifest.landmarks || {};
        const mouthCx = (lm.face_center && lm.face_center[0]) ? lm.face_center[0] + 6.5 : P.mouth.x + 8;
        const gfx = new global.PIXI.Graphics();
        gfx.position.set(mouthCx, P.mouth.y - 1);
        this._dynamicMouthGfx = gfx;
        headGroup.addChild(gfx);
      }

      this._parts.headGroup = headGroup;
      this._rigRoot.addChild(headGroup);
      this._spritesReady = true;
      this._applyEmotionVisuals();
    },

    _layoutCamera() {
      if (!this._app || !this._cameraLayer || !this._manifest) return;
      const W = this._app.screen.width || 1440;
      const H = this._app.screen.height || 900;
      const [cw, ch] = this._manifest.canvas || [960, 1260];

      // Standing thigh-up framing: fit height smoothly with small headroom
      const baseScale = Math.min((H * 0.94) / ch, (W * 0.88) / cw) * 1.12;
      const lm = this._manifest.landmarks || {};
      const faceCenter = lm.face_center || [cw * 0.5, ch * 0.19];

      // Interpolate focal pivot between thigh-up torso center (idle) and upper face (speaking zoom)
      const zoomBlend = Math.max(0, Math.min(1, (this._zoom - 1.0) / 0.38));
      const pivotX = cw * 0.5;
      const pivotY = ch * 0.48 * (1 - zoomBlend) + faceCenter[1] * zoomBlend;

      const screenCenterY = H * (0.49 * (1 - zoomBlend) + 0.36 * zoomBlend);
      this._cameraLayer.pivot.set(pivotX, pivotY);
      this._cameraLayer.position.set(W * 0.5, screenCenterY);
      this._cameraLayer.scale.set(baseScale * this._zoom);
    },

    _applyEmotionVisuals() {
      const cfg = PRESET_VISUALS[this._preset] || PRESET_VISUALS.neutral;
      this._activeExprName = cfg.expr;
      for (const [ename, esp] of Object.entries(this._expressions)) {
        const show = ename === cfg.expr;
        esp.visible = show;
        esp.alpha = show ? 0.94 : 0.0;
      }
      if (this._parts.head) {
        this._parts.head.tint = cfg.tint;
      }
    },

    setState(state) {
      if (typeof state !== 'string' || !VALID_STATES.has(state)) {
        return;
      }
      this._state = state;
      const cfg = PRESET_VISUALS[this._preset] || PRESET_VISUALS.neutral;
      if (state === 'speaking') {
        this._targetZoom = 1.38 + (cfg.zoomBias || 0);
      } else {
        this._targetZoom = 1.0;
      }
    },

    setEmotion(emotionKey) {
      const { preset, normalized } = resolveEmotionEntry(emotionKey);
      this._emotion = normalized;
      this._preset = preset;
      if (this._spritesReady) {
        this._applyEmotionVisuals();
      }
      if (this._state === 'speaking') {
        const cfg = PRESET_VISUALS[this._preset] || PRESET_VISUALS.neutral;
        this._targetZoom = 1.38 + (cfg.zoomBias || 0);
      }
    },

    triggerGesture(gestureKey) {
      const norm = typeof gestureKey === 'string' ? gestureKey.trim().toLowerCase() : 'none';
      this._gesture = VALID_GESTURES.has(norm) ? norm : 'none';
    },

    setMouthMetrics(openY, formX) {
      this._mouthOpen = clamp(openY, 0.0, 1.0, 0.0);
      this._mouthForm = clamp(formX, -1.0, 1.0, 0.0);
    },

    setPointerGaze(normX, normY) {
      this._gazeX = clamp(normX, -1.0, 1.0, 0.0);
      this._gazeY = clamp(normY, -1.0, 1.0, 0.0);
      this._targetHeadTilt = clamp(this._gazeX * 7.5, -18.0, 18.0, 0.0);
    },

    _lastPerfMs: 0,
    _tick(delta) {
      if (!this._spritesReady) return;
      this._frameCount += 1;
      const nowMs = (global.performance && global.performance.now) ? global.performance.now() : Date.now();
      const realDt = this._lastPerfMs > 0 ? Math.min(0.15, Math.max(0.005, (nowMs - this._lastPerfMs) / 1000.0)) : 0.016;
      this._lastPerfMs = nowMs;
      const t = nowMs / 1000.0;

      // 1. Camera smooth zoom interpolation (only relayout when zoom changes)
      if (Math.abs(this._targetZoom - this._zoom) > 0.0002) {
        this._zoom += (this._targetZoom - this._zoom) * Math.min(1.0, realDt * 5.2);
        if (Math.abs(this._targetZoom - this._zoom) <= 0.0002) {
          this._zoom = this._targetZoom;
        }
        this._layoutCamera();
      }

      // 2. Smooth gaze & head tilt
      this._smoothGazeX += (this._gazeX - this._smoothGazeX) * Math.min(1.0, realDt * 8.0);
      this._smoothGazeY += (this._gazeY - this._smoothGazeY) * Math.min(1.0, realDt * 8.0);
      const emoTilt = (PRESET_VISUALS[this._preset] || PRESET_VISUALS.neutral).tiltBias || 0.0;
      const goalTilt = clamp(this._targetHeadTilt + emoTilt, -18.0, 18.0, 0.0);
      this._headTilt += (goalTilt - this._headTilt) * Math.min(1.0, realDt * 6.5);

      // 3. Natural real-time automatic blinking (~2.4s cycle; min < 0.25 and max > 0.65)
      this._blinkElapsed = (this._blinkElapsed + realDt) % 2.4;
      if (this._blinkElapsed < 0.40) {
        const u = this._blinkElapsed / 0.40;
        this._blinkPhase = Math.sin(u * Math.PI);
      } else {
        this._blinkPhase = 0.0;
      }

      // 4. Calm idle breathing & secondary sway (low idle pixel churn, expressive gestures)
      const breath = Math.sin(t * 1.4);
      const sway = Math.sin(t * 1.1);
      const gestureTarget = GESTURE_POSES[this._gesture] || GESTURE_POSES.none;
      const gWave = this._gesture === 'wave' ? Math.sin(t * 7.5) * 0.14 : (this._gesture !== 'none' ? Math.sin(t * 2.4) * 0.03 : 0.0);

      for (const k of ['armL', 'handL', 'armR', 'handR', 'lx', 'ly', 'rx', 'ry', 'bob']) {
        this._armCurr[k] += (gestureTarget[k] - this._armCurr[k]) * Math.min(1.0, realDt * 12.0);
      }

      if (this._parts.torso) {
        this._parts.torso.position.y = this._parts.torso.__baseY + breath * 0.6 + this._armCurr.bob * 0.4;
      }
      if (this._parts.neck) {
        this._parts.neck.position.y = this._parts.neck.__baseY + breath * 0.5 + this._armCurr.bob * 0.4;
      }
      if (this._parts.skirt) {
        this._parts.skirt.rotation = sway * 0.003;
        this._parts.skirt.position.y = this._parts.skirt.__baseY + breath * 0.3;
      }
      if (this._parts.hair_back) {
        this._parts.hair_back.rotation = sway * 0.004 + (this._headTilt * Math.PI / 180) * 0.25;
        this._parts.hair_back.position.y = this._parts.hair_back.__baseY + breath * 0.4;
      }

      // Articulated arms & hands: shoulders stay cleanly seated, hands follow rigid wrist arc
      const breathArm = breath * 0.003;
      if (this._parts.arm_left) {
        const rotL = this._armCurr.armL + breathArm;
        this._parts.arm_left.rotation = rotL;
        this._parts.arm_left.position.set(
          this._parts.arm_left.__baseX,
          this._parts.arm_left.__baseY + breath * 0.5
        );
        if (this._parts.hand_left) {
          const dx = this._parts.hand_left.__baseX - this._parts.arm_left.__baseX;
          const dy = this._parts.hand_left.__baseY - this._parts.arm_left.__baseY;
          const c = Math.cos(rotL);
          const s = Math.sin(rotL);
          this._parts.hand_left.rotation = rotL + this._armCurr.handL;
          this._parts.hand_left.position.set(
            this._parts.arm_left.__baseX + dx * c - dy * s,
            this._parts.arm_left.__baseY + dx * s + dy * c + breath * 0.5
          );
        }
      }
      if (this._parts.arm_right) {
        const rotR = this._armCurr.armR + gWave * 0.45 - breathArm;
        this._parts.arm_right.rotation = rotR;
        this._parts.arm_right.position.set(
          this._parts.arm_right.__baseX,
          this._parts.arm_right.__baseY + breath * 0.5
        );
        if (this._parts.hand_right) {
          const dx = this._parts.hand_right.__baseX - this._parts.arm_right.__baseX;
          const dy = this._parts.hand_right.__baseY - this._parts.arm_right.__baseY;
          const c = Math.cos(rotR);
          const s = Math.sin(rotR);
          this._parts.hand_right.rotation = rotR + this._armCurr.handR + gWave * 0.7;
          this._parts.hand_right.position.set(
            this._parts.arm_right.__baseX + dx * c - dy * s,
            this._parts.arm_right.__baseY + dx * s + dy * c + breath * 0.5
          );
        }
      }

      // Head group + gaze iris shift + blush + blink + lip-sync mouth
      if (this._parts.headGroup) {
        this._parts.headGroup.rotation = (this._headTilt * Math.PI) / 180;
        this._parts.headGroup.position.y = this._parts.headGroup.__baseY + breath * 0.6 + this._armCurr.bob * 0.6;
      }
      for (const eyeKey of ['eye_left', 'eye_right']) {
        const sp = this._parts[eyeKey];
        if (sp) {
          sp.position.set(sp.__baseX + this._smoothGazeX * 3.8, sp.__baseY + this._smoothGazeY * 2.4);
          sp.visible = !this._activeExprName;
        }
      }
      for (const lidKey of ['eyelid_left', 'eyelid_right']) {
        const lid = this._parts[lidKey];
        if (lid) {
          lid.scale.y = Math.max(0.05, this._blinkPhase);
          lid.alpha = this._blinkPhase > 0.08 && this._activeExprName !== 'laugh' ? this._blinkPhase * 0.96 : 0.0;
        }
      }
      if (this._parts.blush) {
        const targetBlush = (PRESET_VISUALS[this._preset] || PRESET_VISUALS.neutral).blush || 0.1;
        this._parts.blush.alpha += (targetBlush - this._parts.blush.alpha) * Math.min(1.0, realDt * 6.0);
      }
      if (this._parts.mouth_open && this._dynamicMouthGfx) {
        const openAmt = this._mouthOpen;
        const form = this._mouthForm;
        if (openAmt > 0.04) {
          this._mouthWasOpen = true;
          this._dynamicMouthGfx.clear();
          const rx = 7.5 * (0.80 + form * 0.30);
          const ry = Math.max(1.8, openAmt * 6.8);
          this._dynamicMouthGfx.lineStyle(1.2, 0x8f4348, 0.85);
          this._dynamicMouthGfx.beginFill(0x52121d, 0.90);
          this._dynamicMouthGfx.drawEllipse(0, 0, rx, ry);
          this._dynamicMouthGfx.endFill();
          this._dynamicMouthGfx.lineStyle(0);
          this._dynamicMouthGfx.beginFill(0xd97382, 0.86);
          this._dynamicMouthGfx.drawEllipse(0, ry * 0.34, rx * 0.60, ry * 0.44);
          this._dynamicMouthGfx.endFill();
        } else if (this._mouthWasOpen) {
          this._mouthWasOpen = false;
          this._dynamicMouthGfx.clear();
        }
      }
    },

    getDebugState() {
      return {
        state: this._state,
        emotion: this._emotion,
        preset: this._preset,
        gesture: this._gesture,
        zoom: Number(this._zoom.toFixed(4)),
        targetZoom: Number(this._targetZoom.toFixed(4)),
        blinkPhase: Number(this._blinkPhase.toFixed(4)),
        mouthOpen: Number(this._mouthOpen.toFixed(4)),
        mouthForm: Number(this._mouthForm.toFixed(4)),
        headTilt: Number(this._headTilt.toFixed(4)),
        frameCount: this._frameCount,
        maxTextureSize: this._maxTextureSize,
        error: this._error,
        fallback: this._fallback,
      };
    },
  };

  global.AvatarEngine = AvatarEngine;
})(window);
