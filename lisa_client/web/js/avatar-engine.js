/**
 * LISA Live2D-Grade Fluid 2D Rigging & 2.5D Portrait Engine
 *
 * Uses PixiJS SimplePlane vertex mesh deformation on unified artwork (zero seams
 * or chopped limbs), 2.5D spherical face-feature parallax, spring hair wave physics,
 * autonomous micro-saccades, smooth expression cross-fading, and audio formant lip-sync.
 *
 * Implements the AvatarEngine JS Contract:
 *   init(containerEl, manifestUrl)
 *   setState(state)
 *   setEmotion(emotionKey)
 *   triggerGesture(gestureKey)
 *   setMouthMetrics(openY, formX)
 *   setPointerGaze(normX, normY)
 *   setUserZoom(factor) / zoomIn() / zoomOut() / resetZoom() / getUserZoom()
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
    neutral:   { expr: null,           blush: 0.12, tint: 0xffffff, tiltBias: 0.0,  zoomBias: 0.00 },
    happy:     { expr: 'warm_smile',   blush: 0.36, tint: 0xffffff, tiltBias: 2.2,  zoomBias: 0.00 },
    laughing:  { expr: 'laugh',        blush: 0.58, tint: 0xffffff, tiltBias: 2.8,  zoomBias: 0.00 },
    tsundere:  { expr: 'playful_wink', blush: 0.48, tint: 0xffffff, tiltBias: -4.4, zoomBias: 0.00 },
    flustered: { expr: 'warm_smile',   blush: 0.96, tint: 0xffdcdc, tiltBias: 4.2,  zoomBias: 0.03 },
    jealous:   { expr: 'serious',      blush: 0.34, tint: 0xffeef2, tiltBias: -3.0, zoomBias: 0.00 },
    angry:     { expr: 'angry',        blush: 0.22, tint: 0xffd2d2, tiltBias: -2.2, zoomBias: 0.00 },
    sad:       { expr: 'sad_worried',  blush: 0.18, tint: 0xdde4ff, tiltBias: -3.8, zoomBias: 0.00 },
    surprised: { expr: 'surprised',    blush: 0.36, tint: 0xffffff, tiltBias: 1.8,  zoomBias: 0.02 },
    whisper:   { expr: 'warm_smile',   blush: 0.58, tint: 0xffeaea, tiltBias: 3.4,  zoomBias: 0.06 },
  };

  // Gestures cue organic head/torso shifts & subtle facial poise (zero chopped arm cutouts)
  const GESTURE_FACE_CUES = {
    none:          { tilt: 0.0,  nod: 0.0,  sway: 0.0,  blushBoost: 0.00 },
    explain:       { tilt: 3.0,  nod: 1.6,  sway: 2.5,  blushBoost: 0.02 },
    open_hands:    { tilt: 2.0,  nod: 1.1,  sway: 1.8,  blushBoost: 0.03 },
    wave:          { tilt: 4.8,  nod: -1.6, sway: 3.5,  blushBoost: 0.08 },
    shy:           { tilt: -5.0, nod: 2.2,  sway: -3.2, blushBoost: 0.24 },
    think:         { tilt: -4.4, nod: -1.4, sway: -2.4, blushBoost: 0.00 },
    celebrate:     { tilt: 4.0,  nod: -2.4, sway: 3.8,  blushBoost: 0.14 },
    point_playful: { tilt: 4.4,  nod: -0.9, sway: 3.0,  blushBoost: 0.06 },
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
    for (const prefix of ['polite_', 'casual_', 'serious_', 'intimate_', 'whisper_']) {
      if (cleaned.startsWith(prefix)) {
        const sub = cleaned.slice(prefix.length);
        if (prefix === 'whisper_') return { preset: 'whisper', normalized: cleaned };
        if (PRESET_VISUALS[sub]) return { preset: sub, normalized: cleaned };
        if (EMOTION_TO_PRESET[sub]) return { preset: EMOTION_TO_PRESET[sub], normalized: cleaned };
      }
    }
    return { preset: 'neutral', normalized: 'neutral' };
  }

  const AvatarEngine = {
    _app: null,
    _container: null,
    _cameraLayer: null,
    _sparkleLayer: null,
    _sparkleMotes: [],
    _rigRoot: null,
    _parts: {},
    _expressions: {},
    _exprEntries: [],
    _bodyMesh: null,
    _manifest: null,
    _baseUrl: '',
    _spritesReady: false,
    _isSoftwareGL: false,

    _state: 'idle',
    _emotion: 'neutral',
    _preset: 'neutral',
    _gesture: 'none',
    _outfit: 'dress',
    _zoom: 1.0,
    _targetZoom: 1.0,
    _userZoom: 1.0,
    _targetUserZoom: 1.0,
    _blinkPhase: 0.0,
    _blinkElapsed: 0.0,
    _blinkCycleCount: 0,
    _mouthOpen: 0.0,
    _mouthForm: 0.0,
    _smoothMouthOpen: 0.0,
    _gazeX: 0.0,
    _gazeY: 0.0,
    _smoothGazeX: 0.0,
    _smoothGazeY: 0.0,
    _sacX: 0.0,
    _sacY: 0.0,
    _sacTimer: 0.0,
    _sacGoalX: 0.0,
    _sacGoalY: 0.0,
    _headTilt: 0.0,
    _targetHeadTilt: 0.0,
    _hairLag: 0.0,
    _gestureTilt: 0.0,
    _gestureNod: 0.0,
    _gestureSway: 0.0,
    _frameCount: 0,
    _maxTextureSize: resolveMaxTextureSize(),
    _error: false,
    _fallback: false,
    _activeExprName: null,
    _lastPerfMs: 0,
    _textureCache: {},

    async init(containerEl, manifestUrl) {
      this._maxTextureSize = resolveMaxTextureSize();
      this._container = containerEl || document.getElementById('pixi-container') || document.body;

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
        const resp = await fetch(cleanUrl, { cache: 'no-cache' });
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
        const hiDpiRes = isSoftwareGL ? 0.50 : Math.min(1.5, Math.max(1.25, global.devicePixelRatio || 1.25));
        this._app = new global.PIXI.Application({
          width: this._container.clientWidth || 1440,
          height: this._container.clientHeight || 900,
          backgroundAlpha: 0,
          forceCanvas: isSoftwareGL,
          antialias: !isSoftwareGL,
          roundPixels: isSoftwareGL,
          autoDensity: true,
          powerPreference: 'high-performance',
          resolution: hiDpiRes,
        });
        if (!isSoftwareGL && this._app.ticker) {
          this._app.ticker.maxFPS = 60;
          document.addEventListener('visibilitychange', () => {
            if (this._app && this._app.ticker) {
              this._app.ticker.maxFPS = document.hidden ? 4 : 60;
            }
          });
        }
        this._container.innerHTML = '';
        this._container.appendChild(this._app.view);

        this._cameraLayer = new global.PIXI.Container();
        this._sparkleLayer = new global.PIXI.Container();
        this._rigRoot = new global.PIXI.Container();
        this._cameraLayer.addChild(this._sparkleLayer);
        this._cameraLayer.addChild(this._rigRoot);
        this._app.stage.addChild(this._cameraLayer);
        this._initSparkleMotes();

        this._app.ticker.add((delta) => this._tick(delta));
        window.addEventListener('resize', () => {
          if (this._app && this._container) {
            this._app.renderer.resize(this._container.clientWidth || 1440, this._container.clientHeight || 900);
          }
          this._layoutCamera();
        });
      }

      await this._loadRigTextures(manifest);
      this._layoutCamera();
      return true;
    },

    _initSparkleMotes() {
      if (!this._sparkleLayer || !global.PIXI || this._isSoftwareGL) return;
      this._sparkleLayer.removeChildren();
      this._sparkleMotes = [];
      const specs = [
        { x: 345, y: 155, r: 2.6, col: 0xffc6d9, spd: 0.75, phase: 0.2, rangeY: 10 },
        { x: 615, y: 185, r: 3.1, col: 0xf7d0a8, spd: 0.62, phase: 1.4, rangeY: 12 },
        { x: 330, y: 310, r: 2.2, col: 0xff9ec2, spd: 0.90, phase: 2.6, rangeY: 9 },
        { x: 625, y: 340, r: 2.5, col: 0xffd7e5, spd: 0.68, phase: 3.7, rangeY: 11 },
        { x: 375, y: 455, r: 2.8, col: 0xf5b895, spd: 0.80, phase: 4.9, rangeY: 10 },
        { x: 585, y: 470, r: 2.3, col: 0xffb3cd, spd: 0.72, phase: 5.5, rangeY: 12 },
      ];
      for (const s of specs) {
        const g = new global.PIXI.Graphics();
        g.beginFill(s.col, 0.24);
        g.drawCircle(0, 0, s.r * 2.2);
        g.endFill();
        g.beginFill(0xfff5f8, 0.85);
        g.drawCircle(0, 0, s.r * 0.85);
        g.endFill();
        g.position.set(s.x, s.y);
        g.alpha = 0.28;
        this._sparkleLayer.addChild(g);
        this._sparkleMotes.push({ node: g, ...s });
      }
    },

    async _loadSprite(relPath) {
      if (this._textureCache[relPath]) {
        return this._textureCache[relPath];
      }
      const url = this._baseUrl + relPath;
      const tex = await global.PIXI.Assets.load(url);
      if (tex && tex.baseTexture) {
        tex.baseTexture.scaleMode = global.PIXI.SCALE_MODES.LINEAR;
        if (!this._isSoftwareGL && global.PIXI.MIPMAP_MODES) {
          tex.baseTexture.mipmap = global.PIXI.MIPMAP_MODES.ON;
        }
      }
      this._textureCache[relPath] = tex;
      return tex;
    },

    async _loadRigTextures(manifest) {
      if (!this._rigRoot || !global.PIXI) return;
      this._rigRoot.removeChildren();
      this._parts = {};
      this._expressions = {};
      this._bodyMesh = null;
      this._spritesReady = false;

      const P = manifest.parts;
      const makeSprite = async (meta, fileOverride) => {
        const tex = await this._loadSprite(fileOverride || meta.file);
        const sp = new global.PIXI.Sprite(tex);
        sp.pivot.set(meta.pivotX || 0, meta.pivotY || 0);
        sp.position.set(meta.x || 0, meta.y || 0);
        sp.__baseX = meta.x || 0;
        sp.__baseY = meta.y || 0;
        return sp;
      };

      // 1. Deformable 2D SimplePlane Mesh on unified seamless body (lightweight 12x16 grid on WebGL, Sprite fallback on Canvas)
      const bodyKey = this._outfit === 'classic' && P.body_classic ? 'body_classic' : (P.body ? 'body' : 'torso');
      if (P[bodyKey]) {
        const bodyMeta = P[bodyKey];
        const tex = await this._loadSprite(bodyMeta.file);
        const canUseMesh = !this._isSoftwareGL && typeof global.PIXI.SimplePlane === 'function';
        if (canUseMesh) {
          const segX = 12;
          const segY = 16;
          const plane = new global.PIXI.SimplePlane(tex, segX, segY);
          plane.pivot.set(bodyMeta.pivotX || 0, bodyMeta.pivotY || 0);
          plane.position.set(bodyMeta.x || 0, bodyMeta.y || 0);
          plane.__baseX = bodyMeta.x || 0;
          plane.__baseY = bodyMeta.y || 0;
          const vBuf = plane.geometry && plane.geometry.getBuffer ? plane.geometry.getBuffer('aVertexPosition') : null;
          if (vBuf && vBuf.data && vBuf.data.length === segX * segY * 2) {
            this._bodyMesh = {
              plane,
              segX,
              segY,
              buf: vBuf,
              baseVerts: Float32Array.from(vBuf.data),
              w: tex.width || 1,
              h: tex.height || 1,
            };
          }
          this._parts.body = plane;
          this._rigRoot.addChild(plane);
        } else {
          const bodySp = new global.PIXI.Sprite(tex);
          bodySp.pivot.set(bodyMeta.pivotX || 0, bodyMeta.pivotY || 0);
          bodySp.position.set(bodyMeta.x || 0, bodyMeta.y || 0);
          bodySp.__baseX = bodyMeta.x || 0;
          bodySp.__baseY = bodyMeta.y || 0;
          this._parts.body = bodySp;
          this._rigRoot.addChild(bodySp);
        }
      }

      // 2. Layered 2.5D Head + Face Parallax Group
      const headGroup = new global.PIXI.Container();
      const headMeta = P.head;
      headGroup.pivot.set(headMeta.x, headMeta.y);
      headGroup.position.set(headMeta.x, headMeta.y);
      headGroup.__baseX = headMeta.x;
      headGroup.__baseY = headMeta.y;

      const headSp = await makeSprite(headMeta);
      this._parts.head = headSp;
      headGroup.addChild(headSp);

      const faceGroup = new global.PIXI.Container();
      faceGroup.__baseX = 0;
      faceGroup.__baseY = 0;
      this._parts.faceGroup = faceGroup;
      headGroup.addChild(faceGroup);

      const attachKeys = ['eye_left', 'eye_right', 'blush', 'eyelid_left', 'eyelid_right'].filter((k) => Boolean(P[k]));
      const loadedHead = await Promise.all(attachKeys.map(async (k) => [k, await makeSprite(P[k])]));
      const headMap = Object.fromEntries(loadedHead);

      for (const k of ['eye_left', 'eye_right']) {
        if (headMap[k]) {
          this._parts[k] = headMap[k];
          faceGroup.addChild(headMap[k]);
        }
      }

      if (manifest.expressions) {
        const exprPairs = await Promise.all(
          Object.entries(manifest.expressions).map(async ([ename, emeta]) => [ename, await makeSprite(emeta)])
        );
        for (const [ename, esp] of exprPairs) {
          esp.alpha = 0;
          esp.visible = false;
          this._expressions[ename] = esp;
          faceGroup.addChild(esp);
        }
      }

      if (headMap.blush) {
        headMap.blush.alpha = 0.12;
        this._parts.blush = headMap.blush;
        faceGroup.addChild(headMap.blush);
      }

      for (const lidKey of ['eyelid_left', 'eyelid_right']) {
        if (headMap[lidKey]) {
          headMap[lidKey].scale.y = 0.0;
          headMap[lidKey].alpha = 0.0;
          this._parts[lidKey] = headMap[lidKey];
          faceGroup.addChild(headMap[lidKey]);
        }
      }

      // 3. Real artist-drawn lip-sync mouth layers (mid 'o' and wide 'a')
      if (P.mouth) {
        const midFile = P.mouth.mid_file || P.mouth.open_file;
        const wideFile = P.mouth.wide_file || P.mouth.open_file;
        const [mMid, mWide] = await Promise.all([
          makeSprite(P.mouth, midFile),
          makeSprite(P.mouth, wideFile),
        ]);
        mMid.alpha = 0;
        mMid.visible = false;
        mWide.alpha = 0;
        mWide.visible = false;
        this._parts.mouth_mid = mMid;
        this._parts.mouth_wide = mWide;
        faceGroup.addChild(mMid);
        faceGroup.addChild(mWide);
      }

      this._parts.headGroup = headGroup;
      this._rigRoot.addChild(headGroup);
      this._exprEntries = Object.entries(this._expressions);
      this._spritesReady = true;
      this._applyEmotionVisuals();

      // Pre-warm alternate outfit texture lazily so outfit toggle is instantaneous
      const altKey = this._outfit === 'classic' ? 'body' : 'body_classic';
      if (P[altKey] && P[altKey].file) {
        global.setTimeout(() => {
          this._loadSprite(P[altKey].file).catch(() => {});
        }, 1200);
      }
    },

    _layoutCamera() {
      if (!this._app || !this._cameraLayer || !this._manifest) return;
      const W = this._app.screen.width || 1440;
      const H = this._app.screen.height || 900;
      const [cw, ch] = this._manifest.canvas || [960, 1260];
      const lm = this._manifest.landmarks || {};
      const faceCenter = lm.face_center || [cw * 0.5, ch * 0.19];
      const bustBottomY = Number(lm.bust_bottom_y || 645);

      const bustSpanH = bustBottomY + 25;
      const baseScale = Math.min((H * 0.96) / bustSpanH, (W * 0.92) / 620);
      const totalZoom = this._zoom * this._userZoom;

      let pivotY;
      let screenCenterY;
      if (totalZoom >= 1.0) {
        const inBlend = Math.min(1.0, (totalZoom - 1.0) / 0.45);
        pivotY = 342 * (1 - inBlend) + (faceCenter[1] + 24) * inBlend;
        screenCenterY = H * (0.50 * (1 - inBlend) + 0.42 * inBlend);
      } else {
        const outBlend = Math.min(1.0, (1.0 - totalZoom) / 0.45);
        pivotY = 342 * (1 - outBlend) + (ch * 0.48) * outBlend;
        screenCenterY = H * (0.50 * (1 - outBlend) + 0.49 * outBlend);
      }

      this._cameraLayer.pivot.set(cw * 0.5, pivotY);
      this._cameraLayer.position.set(W * 0.5, screenCenterY);
      this._cameraLayer.scale.set(baseScale * totalZoom);
    },

    _applyEmotionVisuals() {
      const cfg = PRESET_VISUALS[this._preset] || PRESET_VISUALS.neutral;
      this._activeExprName = cfg.expr;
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
        this._targetZoom = 1.24 + (cfg.zoomBias || 0);
      } else if (state === 'listening') {
        this._targetZoom = 1.07;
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
        this._targetZoom = 1.24 + (cfg.zoomBias || 0);
      }
    },

    triggerGesture(gestureKey) {
      const norm = typeof gestureKey === 'string' ? gestureKey.trim().toLowerCase() : 'none';
      this._gesture = VALID_GESTURES.has(norm) ? norm : 'none';
    },

    async setOutfit(outfitName) {
      const target = outfitName === 'classic' ? 'classic' : 'dress';
      this._outfit = target;
      if (!this._spritesReady || !this._manifest || !this._parts.body) return target;
      const P = this._manifest.parts || {};
      const meta = target === 'classic' && P.body_classic ? P.body_classic : P.body;
      if (!meta || !meta.file) return target;
      try {
        const tex = await this._loadSprite(meta.file);
        this._parts.body.texture = tex;
        this._parts.body.pivot.set(meta.pivotX || 0, meta.pivotY || 0);
        this._parts.body.__baseX = meta.x || 0;
        this._parts.body.__baseY = meta.y || 0;
        if (this._bodyMesh && this._bodyMesh.buf) {
          this._bodyMesh.w = tex.width || 1;
          this._bodyMesh.h = tex.height || 1;
        }
      } catch (_err) {}
      return target;
    },

    getOutfit() {
      return this._outfit;
    },

    setUserZoom(factor) {
      this._targetUserZoom = clamp(factor, 0.55, 1.85, 1.0);
    },

    getUserZoom() {
      return Number(this._targetUserZoom.toFixed(2));
    },

    zoomIn(step = 0.15) {
      this.setUserZoom(this._targetUserZoom + step);
      return this.getUserZoom();
    },

    zoomOut(step = 0.15) {
      this.setUserZoom(this._targetUserZoom - step);
      return this.getUserZoom();
    },

    resetZoom() {
      this._targetUserZoom = 1.0;
      return 1.0;
    },

    setMouthMetrics(openY, formX) {
      this._mouthOpen = clamp(openY, 0.0, 1.0, 0.0);
      this._mouthForm = clamp(formX, -1.0, 1.0, 0.0);
    },

    setPointerGaze(normX, normY) {
      this._gazeX = clamp(normX, -1.0, 1.0, 0.0);
      this._gazeY = clamp(normY, -1.0, 1.0, 0.0);
      this._targetHeadTilt = clamp(this._gazeX * 5.2, -14.0, 14.0, 0.0);
    },

    _deformBodyMesh(t, breath, swayX, headTiltDeg, openAmt) {
      const mesh = this._bodyMesh;
      if (!mesh) return;
      const { segX, segY, buf, baseVerts, w, h } = mesh;
      const data = buf.data;
      const invWm1 = 1.0 / Math.max(1, segX - 1);
      const invHm1 = 1.0 / Math.max(1, segY - 1);
      const headRad = (headTiltDeg * Math.PI) / 180.0;

      for (let iy = 0; iy < segY; iy += 1) {
        const v = iy * invHm1;
        // Upper torso weight: max near shoulders/neck, anchored near belt/skirt bottom
        const upperW = Math.max(0.0, 1.0 - v * 1.18);
        const hairV = Math.max(0.0, Math.min(1.0, (v - 0.10) / 0.22));
        for (let ix = 0; ix < segX; ix += 1) {
          const u = ix * invWm1;
          const pIdx = (iy * segX + ix) * 2;
          let bx = baseVerts[pIdx];
          let by = baseVerts[pIdx + 1];

          // 1. Torso/chest breathing expansion & subtle speech rise
          const dcx = (u - 0.50) / 0.23;
          const dcy = (v - 0.31) / 0.14;
          const chestGaussian = Math.exp(-(dcx * dcx + dcy * dcy));
          bx += (u - 0.50) * (breath * 7.0 + openAmt * 2.5) * chestGaussian;
          by -= (breath * 2.6 + openAmt * 1.3) * chestGaussian;

          // 2. Smooth organic upper-torso sway & cursor follow lean
          bx += swayX * upperW * 3.8;
          by += Math.abs(swayX) * upperW * 0.6;

          // 3. Neck tracking seamlessly into headGroup base so collar & chin never gap
          const dnx = (u - 0.50) / 0.14;
          const dny = (v - 0.05) / 0.08;
          const neckW = Math.exp(-(dnx * dnx + dny * dny));
          bx += Math.sin(headRad) * 6.5 * neckW;

          // 4. Long burgundy hair silk-wave physics & spring drag behind head turns
          const outerDist = Math.abs(u - 0.50) - 0.17;
          if (outerDist > 0 && hairV > 0) {
            const hairW = Math.min(1.0, outerDist / 0.24) * hairV;
            const sidePhase = u > 0.50 ? 0.85 : 0.0;
            const waveX = Math.sin(t * 1.72 - v * 6.8 + sidePhase) * (2.6 + Math.abs(this._hairLag) * 0.22);
            const waveY = Math.cos(t * 1.35 - v * 5.2 + sidePhase) * 1.1;
            bx += (waveX + this._hairLag * 0.55) * hairW;
            by += waveY * hairW;
          }

          data[pIdx] = bx;
          data[pIdx + 1] = by;
          void w;
          void h;
        }
      }
      buf.update();
    },

    _tick(_delta) {
      if (!this._spritesReady) return;
      this._frameCount += 1;
      const nowMs = (global.performance && global.performance.now) ? global.performance.now() : Date.now();
      const realDt = this._lastPerfMs > 0 ? Math.min(0.15, Math.max(0.005, (nowMs - this._lastPerfMs) / 1000.0)) : 0.016;
      this._lastPerfMs = nowMs;
      const t = nowMs / 1000.0;

      // 1. Smooth state zoom & user manual zoom interpolation
      let camDirty = false;
      if (Math.abs(this._targetZoom - this._zoom) > 0.0002) {
        this._zoom += (this._targetZoom - this._zoom) * Math.min(1.0, realDt * 4.8);
        if (Math.abs(this._targetZoom - this._zoom) <= 0.0002) this._zoom = this._targetZoom;
        camDirty = true;
      }
      if (Math.abs(this._targetUserZoom - this._userZoom) > 0.0002) {
        this._userZoom += (this._targetUserZoom - this._userZoom) * Math.min(1.0, realDt * 8.0);
        if (Math.abs(this._targetUserZoom - this._userZoom) <= 0.0002) this._userZoom = this._targetUserZoom;
        camDirty = true;
      }
      if (camDirty) {
        this._layoutCamera();
      }

      // 2. Eye micro-saccades + gaze + organic Live2D-like idle head/torso rhythm
      this._sacTimer -= realDt;
      if (this._sacTimer <= 0) {
        this._sacTimer = 1.9 + ((Math.sin(t * 3.7) + 1.0) * 0.8);
        this._sacGoalX = Math.sin(t * 5.3) * 0.13;
        this._sacGoalY = Math.cos(t * 4.1) * 0.08;
      }
      this._sacX += (this._sacGoalX - this._sacX) * Math.min(1.0, realDt * 6.0);
      this._sacY += (this._sacGoalY - this._sacY) * Math.min(1.0, realDt * 6.0);

      this._smoothGazeX += (this._gazeX - this._smoothGazeX) * Math.min(1.0, realDt * 8.5);
      this._smoothGazeY += (this._gazeY - this._smoothGazeY) * Math.min(1.0, realDt * 8.5);

      const emoCfg = PRESET_VISUALS[this._preset] || PRESET_VISUALS.neutral;
      const gCue = GESTURE_FACE_CUES[this._gesture] || GESTURE_FACE_CUES.none;
      this._gestureTilt += (gCue.tilt - this._gestureTilt) * Math.min(1.0, realDt * 7.0);
      this._gestureNod += (gCue.nod - this._gestureNod) * Math.min(1.0, realDt * 7.0);
      this._gestureSway += (gCue.sway - this._gestureSway) * Math.min(1.0, realDt * 6.0);

      const openAmt = Math.max(this._mouthOpen, this._smoothMouthOpen);
      const isSpeaking = this._state === 'speaking' || openAmt > 0.05;
      const idleHeadDrift = Math.sin(t * 0.68) * 1.45 + Math.cos(t * 1.13) * 0.65;
      const speechBobTilt = isSpeaking ? Math.sin(t * 4.4) * (0.9 + openAmt * 1.8) : 0.0;
      const speechBobNod = isSpeaking ? Math.abs(Math.sin(t * 5.6)) * (0.6 + openAmt * 1.9) : 0.0;

      const goalTilt = clamp(
        this._targetHeadTilt + (emoCfg.tiltBias || 0.0) + this._gestureTilt + idleHeadDrift + speechBobTilt,
        -16.0,
        16.0,
        0.0
      );
      this._headTilt += (goalTilt - this._headTilt) * Math.min(1.0, realDt * 6.5);
      this._hairLag += (-this._headTilt - this._hairLag) * Math.min(1.0, realDt * 3.8);

      // 3. Natural real-time blinking (~2.4s cycle + occasional rapid double-blink)
      const prevElapsed = this._blinkElapsed;
      this._blinkElapsed = (this._blinkElapsed + realDt) % 2.4;
      if (this._blinkElapsed < prevElapsed) {
        this._blinkCycleCount += 1;
      }
      const isDoubleBlink = (this._blinkCycleCount % 3) === 2;
      if (this._blinkElapsed < 0.34) {
        this._blinkPhase = Math.sin((this._blinkElapsed / 0.34) * Math.PI);
      } else if (isDoubleBlink && this._blinkElapsed >= 0.44 && this._blinkElapsed < 0.72) {
        this._blinkPhase = Math.sin(((this._blinkElapsed - 0.44) / 0.28) * Math.PI) * 0.92;
      } else {
        this._blinkPhase = 0.0;
      }

      // 4. Unified breathing, organic torso sway, 2D vertex mesh deformation & 2.5D head coupling
      const breath = Math.sin(t * 1.42) * 0.75 + Math.sin(t * 0.71) * 0.25;
      const torsoSwayX = this._smoothGazeX * 0.65 + Math.sin(t * 0.74) * 0.45 + this._gestureSway * 0.25;
      if (this._bodyMesh) {
        this._deformBodyMesh(t, breath, torsoSwayX, this._headTilt, openAmt);
      }
      if (this._parts.body) {
        this._parts.body.position.x = this._parts.body.__baseX + torsoSwayX * 1.2;
        this._parts.body.position.y = this._parts.body.__baseY + breath * 0.85;
      }
      if (this._parts.headGroup) {
        this._parts.headGroup.rotation = (this._headTilt * Math.PI) / 180;
        this._parts.headGroup.position.x = this._parts.headGroup.__baseX + torsoSwayX * 2.4 + Math.sin((this._headTilt * Math.PI) / 180) * 3.0;
        this._parts.headGroup.position.y = this._parts.headGroup.__baseY + breath * 1.05 + this._gestureNod * 0.85 + speechBobNod;
      }
      if (this._parts.faceGroup) {
        const lx = this._smoothGazeX + this._sacX + Math.sin(t * 0.68) * 0.10;
        const ly = this._smoothGazeY + this._sacY + Math.cos(t * 0.92) * 0.06;
        this._parts.faceGroup.position.set(lx * 3.4, ly * 2.2 + openAmt * 1.1);
      }

      // 5. Smooth expression cross-fading (cached entries array: zero per-frame allocation)
      const exprEntries = this._exprEntries;
      for (let i = 0; i < exprEntries.length; i += 1) {
        const ename = exprEntries[i][0];
        const esp = exprEntries[i][1];
        const targetA = ename === this._activeExprName ? 1.0 : 0.0;
        if (Math.abs(esp.alpha - targetA) > 0.01) {
          esp.alpha += (targetA - esp.alpha) * Math.min(1.0, realDt * 9.5);
        } else {
          esp.alpha = targetA;
        }
        esp.visible = esp.alpha > 0.015;
      }

      // 6. Eyes & natural eyelids + subtle affectionate dilation on happy/flustered/listening
      const hideOpenEyes = this._activeExprName === 'laugh' || this._activeExprName === 'playful_wink';
      const irisBoost = (this._preset === 'happy' || this._preset === 'flustered' || this._preset === 'surprised' || this._state === 'listening') ? 1.05 : 1.0;
      for (const eyeKey of ['eye_left', 'eye_right']) {
        const sp = this._parts[eyeKey];
        if (sp) {
          sp.position.set(
            sp.__baseX + (this._smoothGazeX + this._sacX) * 2.8,
            sp.__baseY + (this._smoothGazeY + this._sacY) * 1.9
          );
          sp.scale.set(irisBoost);
          sp.visible = !this._activeExprName;
        }
      }
      for (const lidKey of ['eyelid_left', 'eyelid_right']) {
        const lid = this._parts[lidKey];
        if (lid) {
          if (hideOpenEyes) {
            lid.alpha = 0.0;
            lid.scale.y = 0.05;
          } else {
            lid.scale.y = 0.10 + this._blinkPhase * 0.90;
            lid.alpha = this._blinkPhase > 0.06 ? Math.min(0.98, this._blinkPhase * 1.12) : 0.0;
          }
        }
      }

      // 7. Cheek blush & soft rose sparkle motes
      if (this._parts.blush) {
        const blushPulse = (this._preset === 'flustered' || this._preset === 'happy' || this._preset === 'laughing') ? (Math.sin(t * 2.6) * 0.05) : 0.0;
        const targetBlush = Math.min(1.0, (emoCfg.blush || 0.12) + (gCue.blushBoost || 0.0) + blushPulse);
        this._parts.blush.alpha += (targetBlush - this._parts.blush.alpha) * Math.min(1.0, realDt * 6.0);
      }
      const motes = this._sparkleMotes;
      if (motes.length > 0) {
        const emoBoost = (this._state === 'speaking' || this._preset === 'happy' || this._preset === 'laughing' || this._preset === 'flustered') ? 0.55 : 0.28;
        for (let i = 0; i < motes.length; i += 1) {
          const m = motes[i];
          const ph = t * m.spd + m.phase;
          m.node.position.x = m.x + Math.cos(ph * 0.7) * 5.0;
          m.node.position.y = m.y + Math.sin(ph) * m.rangeY;
          m.node.alpha = emoBoost * (0.45 + 0.55 * (0.5 + 0.5 * Math.sin(ph * 1.6)));
        }
      }

      // 8. Artist-drawn audio-synced lip movement (mouth_mid <-> mouth_wide + dynamic jaw scale)
      this._smoothMouthOpen += (this._mouthOpen - this._smoothMouthOpen) * Math.min(1.0, realDt * 18.0);
      const mMid = this._parts.mouth_mid;
      const mWide = this._parts.mouth_wide;
      if (mMid && mWide) {
        const effOpen = Math.max(this._mouthOpen, this._smoothMouthOpen);
        if (effOpen > 0.04) {
          const wideMix = clamp((effOpen - 0.25) * 1.45 + Math.max(0, this._mouthForm) * 0.48, 0.0, 1.0, 0.0);
          const overallAlpha = Math.min(1.0, effOpen * 3.1);
          const scaleY = 0.78 + effOpen * 0.30;
          const jawDip = effOpen * 1.25;
          mMid.visible = true;
          mWide.visible = true;
          mMid.alpha = overallAlpha * (1.0 - wideMix);
          mWide.alpha = overallAlpha * wideMix;
          mMid.scale.set(0.96 - Math.max(0, -this._mouthForm) * 0.08, scaleY);
          mWide.scale.set(0.95 + Math.max(0, this._mouthForm) * 0.10, scaleY);
          mMid.position.y = mMid.__baseY + jawDip;
          mWide.position.y = mWide.__baseY + jawDip;
        } else {
          mMid.visible = false;
          mWide.visible = false;
          mMid.alpha = 0.0;
          mWide.alpha = 0.0;
        }
      }
    },

    getDebugState() {
      return {
        state: this._state,
        emotion: this._emotion,
        preset: this._preset,
        gesture: this._gesture,
        outfit: this._outfit || 'dress',
        zoom: Number(this._zoom.toFixed(4)),
        targetZoom: Number(this._targetZoom.toFixed(4)),
        userZoom: Number(this._userZoom.toFixed(4)),
        targetUserZoom: Number(this._targetUserZoom.toFixed(4)),
        blinkPhase: Number(this._blinkPhase.toFixed(4)),
        mouthOpen: Number(this._mouthOpen.toFixed(4)),
        mouthForm: Number(this._mouthForm.toFixed(4)),
        headTilt: Number(this._headTilt.toFixed(4)),
        frameCount: this._frameCount,
        maxTextureSize: this._maxTextureSize,
        meshActive: Boolean(this._bodyMesh),
        error: this._error,
        fallback: this._fallback,
      };
    },
  };

  global.AvatarEngine = AvatarEngine;
})(window);
