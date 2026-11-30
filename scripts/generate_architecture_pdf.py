"""Generate the official LISA V1.0.1 Full Architecture PDF (`docs/LISA-V1.0-Architecture.pdf`).

Uses PySide6 QPdfWriter + QTextDocument (offscreen) with crisp typography,
embedded LISA V1.0.1 flagship icon, and clean multi-page pagination.
"""
from __future__ import annotations

import base64
from pathlib import Path
import sys

from PySide6.QtCore import QMarginsF, QSizeF
from PySide6.QtGui import QFontDatabase, QPageLayout, QPageSize, QPdfWriter, QTextDocument
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
OUT_PDF = ROOT / "docs" / "LISA-V1.0-Architecture.pdf"
ICON_PNG = ROOT / "assets" / "icon" / "lisa-v1-256.png"


def _icon_data_uri() -> str:
    if ICON_PNG.is_file():
        b64 = base64.b64encode(ICON_PNG.read_bytes()).decode("ascii")
        return f"data:image/png;base64,{b64}"
    return ""


def build_html() -> str:
    icon_uri = _icon_data_uri()
    icon_tag = (
        f'<img src="{icon_uri}" width="72" height="72" style="border-radius:14px;" />'
        if icon_uri
        else ""
    )

    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8" />
<style>
  body {{
    font-family: "Segoe UI", Arial, sans-serif;
    color: #1d161a;
    font-size: 10pt;
    line-height: 1.5;
    margin: 0;
    padding: 0;
  }}
  .hero {{
    background-color: #140910;
    color: #f8edf1;
    padding: 20px 24px;
    border-radius: 10px;
    border-left: 6px solid #c1264b;
    margin-bottom: 18px;
  }}
  .hero h1 {{
    margin: 0 0 4px 0;
    font-size: 20pt;
    color: #ffffff;
    letter-spacing: 0.4px;
  }}
  .hero p {{
    margin: 4px 0 0 0;
    color: #dfb4c1;
    font-size: 9.5pt;
  }}
  .badge-row {{
    margin-top: 10px;
    font-size: 8.5pt;
    color: #f2c9a0;
    font-weight: 600;
  }}
  h2 {{
    color: #8b1232;
    font-size: 13pt;
    border-bottom: 1.5px solid #e7ccd4;
    padding-bottom: 4px;
    margin-top: 18px;
    margin-bottom: 8px;
  }}
  h3 {{
    color: #2f1821;
    font-size: 10.5pt;
    margin-top: 10px;
    margin-bottom: 4px;
  }}
  table {{
    width: 100%;
    border-collapse: collapse;
    margin: 10px 0 14px 0;
    font-size: 9pt;
  }}
  th {{
    background-color: #2a0d19;
    color: #ffffff;
    text-align: left;
    padding: 6px 8px;
    border: 1px solid #441629;
  }}
  td {{
    padding: 6px 8px;
    border: 1px solid #e2d5da;
    vertical-align: top;
  }}
  tr:nth-child(even) td {{
    background-color: #faf5f7;
  }}
  code {{
    font-family: Consolas, "Courier New", monospace;
    background-color: #f3e9ed;
    padding: 1px 4px;
    border-radius: 3px;
    font-size: 8.5pt;
    color: #6d102b;
  }}
  .callout {{
    background-color: #fdf6f8;
    border-left: 4px solid #a61e3f;
    padding: 10px 12px;
    margin: 10px 0;
    font-size: 9.5pt;
  }}
  .arch-box {{
    font-family: Consolas, "Courier New", monospace;
    font-size: 6.7pt;
    background-color: #160c12;
    color: #f4dde4;
    padding: 10px 12px;
    border-radius: 8px;
    white-space: pre;
    margin: 10px 0 14px 0;
  }}
  ul {{
    margin: 4px 0 10px 18px;
  }}
  li {{
    margin-bottom: 3px;
  }}
</style>
</head>
<body>
  <table width="100%" cellspacing="0" cellpadding="14" bgcolor="#140910" style="border:none; border-left: 6px solid #c1264b; margin-bottom: 16px;">
    <tr>
      <td style="border:none; width:84px; vertical-align:middle; background-color:#140910;">{icon_tag}</td>
      <td style="border:none; vertical-align:middle; background-color:#140910; color:#f8edf1;">
        <div style="font-size:18pt; font-weight:bold; color:#ffffff; margin-bottom:4px;">LISA V1.0.2 — System Architecture &amp; Engineering Blueprint</div>
        <div style="font-size:9.5pt; color:#dfb4c1; margin-bottom:6px;"><strong>KITTY CORP · KITTY LABS</strong> · Notice Ref: <code>KC-NOT-2026-003</code> · support@thekittycorp.com</div>
        <div style="font-size:8.5pt; color:#f2c9a0; font-weight:bold;">Version 1.0.2 (Active Pre-Release) &nbsp;|&nbsp; Founders: Virat Anand (CEO) &amp; Aman (CTO) &nbsp;|&nbsp; India (Primary)</div>
      </td>
    </tr>
  </table>

  <h2>1. Vision, Product Direction &amp; Independence (KC-NOT-2026-003)</h2>
  <p>
    <strong>LISA</strong> is <strong>KITTY CORP's</strong> unified multilingual personal AI companion built primarily for the Indian consumer
    market with future international expansion. Rather than maintaining standalone predecessors, KITTY CORP consolidates
    its previous <em>KITTY AI</em> backend architecture, prior AI research, and earlier character concepts into one modular
    foundation covering conversational intelligence, an expressive virtual character, and cross-platform clients.
  </p>
  <div class="callout">
    <strong>Independent Engineering &amp; Non-Affiliation:</strong> All research and implementation are conducted independently,
    informed by publicly available desktop companion concepts such as Amica, with no implied ownership or affiliation with
    any third-party project. Personal hardware (ESP32 servo/buzzer/ultrasonic) remains an isolated opt-in module.
  </div>

  <h2>2. High-Level System Topology</h2>
  <div class="arch-box">+---------------------------------------------------------------------------+
|                    LISA V1.0.2 PRESENTATION CLIENTS                       |
| [Windows .exe / PySide6 Qt6]  [Android .apk WebView]  [macOS .app / Web]  |
|  - Animated Kitty Corp Intro Video (`assets/kitty-corp-intro.mp4`)        |
|  - PixiJS 8 Stage: 12x16 Mesh + 2.5D Parallax + A/I/U/E/O Vowel Lip-Sync  |
+-------------------------------------+-------------------------------------+
                                      | HTTP REST + SSE (/api/chat) + WS
                                      v
+---------------------------------------------------------------------------+
|         UNIFIED BACKEND (`lisa_server` &amp; `lisa_launcher.py`)              |
|  Auth &amp; RBAC (`auth/security.py`)   |  Companion Mind (`brain/mind.py`)   |
|   - PBKDF2 Owner Passcode           |   - Filler -> Deep -> Reflection    |
|   - Signed HMAC Bearer Tokens       |   - [emotion] / [gesture:] Parser   |
|   - Fernet Encrypted Secret Vault   |   - KITTY CORP (`kitty_corp.py`)    |
+-------------------------------------+-------------------------------------+
|  Extensible Model Registry (`brain/registry.py`) -> `/api/v1/models`      |
|   - Chat LLM: KITTY AI, Cloudflare, Groq, OpenRouter, OpenAI, Gemini, etc |
|   - Voice TTS: Amika GPT-SoVITS V1 (67-emo), Fish, ElevenLabs, MeloTTS    |
|   - Speech STT: Groq Whisper Turbo, OpenAI Whisper-1, Cloudflare Whisper  |
|   - Zero-Code Extension: `&lt;data_dir&gt;/custom_models.json`                  |
+-------------------------------------+-------------------------------------+
|  SQLite Memory (`memory/store.py`)  |  Optional ESP32 (`esp32_serial.py`) |
|   - Strictly Owner-Isolated CRUD    |   - Disabled by default (Opt-In)    |
+-------------------------------------+-------------------------------------+
                                      | Optional Cloud Serverless Route
                                      v
+---------------------------------------------------------------------------+
|       SERVERLESS EDGE WORKER (`deploy/cloudflare_worker/worker.js`)       |
|   - Cloudflare Workers AI Free Tier + Bearer Gate + SSE `/api/chat`       |
+---------------------------------------------------------------------------+</div>

  <h2>3. Module Inventory &amp; Responsibilities</h2>
  <table>
    <tr>
      <th style="width:24%;">Package / Path</th>
      <th style="width:24%;">Layer</th>
      <th style="width:52%;">Responsibilities</th>
    </tr>
    <tr>
      <td><code>lisa_launcher.py</code></td>
      <td>Unified Entry</td>
      <td>Starts embedded Uvicorn backend on localhost in-process (zero 2-terminal setup) and launches Qt6 flagship GUI. Handles Windows/macOS frozen paths cleanly.</td>
    </tr>
    <tr>
      <td><code>lisa_client/web/</code></td>
      <td>PixiJS Stage</td>
      <td>Boots animated Kitty Corp splash video, renders sharpened breast-up/full portrait (Velvet Dress + Classic outfits with texture cache), 2.5D eye/head parallax, vowel lip-sync, Deliberate Memory CRUD, model catalog autocomplete, and responsive Settings drawer.</td>
    </tr>
    <tr>
      <td><code>scripts/build_lisa_rig.py</code></td>
      <td>Asset Pipeline</td>
      <td>Produces seam-free defringed sprites (<code>body.png</code>, <code>body_classic.png</code>, 8 expressions, bokeh <code>stage_bg.png</code>, <code>rig.json</code>) from local references.</td>
    </tr>
    <tr>
      <td><code>lisa_server/brain/</code></td>
      <td>Intelligence</td>
      <td><code>mind.py</code> (dialogue + tags), <code>persona.py</code> (unfiltered/tunable style), <code>providers.py</code> (LLM connectors), <code>kitty_ai.py</code> (Google/SSE client), <code>registry.py</code> (model catalog).</td>
    </tr>
    <tr>
      <td><code>lisa_server/voice/</code></td>
      <td>Audio &amp; Speech</td>
      <td><code>amika_voice.py</code> (69-&gt;67 OpenAmika GPT-SoVITS emotion mapper), <code>tts.py</code> (Fish, ElevenLabs, OpenAI, Cloudflare MeloTTS, SAPI5 SSML), <code>stt.py</code> &amp; <code>vad.py</code>.</td>
    </tr>
    <tr>
      <td><code>shared/lisa_protocol/</code></td>
      <td>Contracts</td>
      <td>Strict Pydantic v2 schemas for WebSocket frames, REST settings, secret leakage blocking, and bounded ESP32 hardware validation.</td>
    </tr>
    <tr>
      <td><code>deploy/cloudflare_worker/</code></td>
      <td>Cloud Edge</td>
      <td>Standalone KITTY AI / LISA Cloudflare Worker (`wrangler.toml` + `worker.js`) for serverless SSE chat on mobile/remote clients.</td>
    </tr>
  </table>

  <h2>4. Real-Time Stage Rendering &amp; Lip-Sync Pipeline</h2>
  <ul>
    <li><strong>Lightweight 2D Mesh &amp; 2.5D Rig (<code>avatar-engine.js</code>):</strong> Uses a single high-resolution seam-free body illustration driven by a <code>12x16</code> <code>PIXI.SimplePlane</code> grid for smooth breathing, subtle head sway, eye saccades, blinking, and hair-strand oscillation without choppy detached limbs.</li>
    <li><strong>Depth-of-Field Framing:</strong> Sharp foreground character against Gaussian-blurred studio bokeh (<code>stage_bg.png</code> + user blur slider), defaulting to crisp breast-up framing with live zoom controls (<code>-</code> / <code>100%</code> / <code>+</code> / mouse wheel).</li>
    <li><strong>Formant Vowel Lip-Sync (<code>audio-player.js</code>):</strong> Real-time WebAudio FFT computes F1/F2 spectral centroid ratios per animation frame to drive distinct <code>A</code>, <code>I</code>, <code>U</code>, <code>E</code>, <code>O</code> mouth morph targets synced to speech amplitude.</li>
    <li><strong>Visibility Power Saving:</strong> Automatically throttles PixiJS ticker from <code>60 FPS</code> (focused) down to <code>4 FPS</code> when minimized/backgrounded to keep idle CPU &amp; GPU load near zero.</li>
  </ul>

  <h2>5. Extensible AI Model &amp; KITTY AI Integration</h2>
  <p>LISA V1.0.2 exposes unified dual API surfaces on every server boot, backed by event-loop-scoped HTTP connection pooling (<code>http_pool.py</code>) and concurrent sentence TTS synthesis pipelining:</p>
  <table>
    <tr>
      <th style="width:28%;">Endpoint</th>
      <th style="width:16%;">Protocol</th>
      <th style="width:56%;">Purpose</th>
    </tr>
    <tr>
      <td><code>/ws/v1/dialog</code></td>
      <td>WebSocket</td>
      <td>Full-duplex streaming voice + text turns, instant barge-in interrupt, sentence-level TTS WAV/MP3 streaming, and expression cues.</td>
    </tr>
    <tr>
      <td><code>POST /api/chat</code></td>
      <td>HTTP SSE</td>
      <td>KITTY AI v2 compatible Server-Sent Events stream (`token` / `done` events) powered by the active LISA model.</td>
    </tr>
    <tr>
      <td><code>GET /api/v1/models</code></td>
      <td>HTTP JSON</td>
      <td>Live registry of all LLM, TTS, and STT models plus hot-loaded entries from <code>&lt;data_dir&gt;/custom_models.json</code>.</td>
    </tr>
    <tr>
      <td><code>POST /api/v1/settings/test_voice</code></td>
      <td>HTTP JSON</td>
      <td>Instant voice synthesis audit endpoint returning Base64 WAV/MP3 audio + active provider telemetry.</td>
    </tr>
    <tr>
      <td><code>/api/v1/kitty/*</code></td>
      <td>HTTP JSON</td>
      <td>Browser-mediated Google pairing (`login/start`, `login/poll`, `status`, `logout`) synced directly into LISA's encrypted keystore.</td>
    </tr>
  </table>

  <h3>Adding Future AI Models</h3>
  <ol>
    <li><strong>Zero-Code Catalog Addition:</strong> Add an entry to <code>&lt;data_dir&gt;/custom_models.json</code> (list of <code>{{id, provider, kind, label, tier}}</code>) and it immediately appears in <code>GET /api/v1/models</code>.</li>
    <li><strong>New Provider Connector:</strong> Implement a single async generator/adapter in <code>lisa_server/brain/providers.py</code> or <code>lisa_server/voice/tts.py</code> and register it in <code>brain/registry.py</code>.</li>
  </ol>

  <h2>6. Security, Privacy &amp; Personal Hardware Boundary</h2>
  <ul>
    <li><strong>Owner vs. Visitor RBAC:</strong> Unauthenticated or visitor sockets operate with zero access to settings, API keys, long-term SQLite memories, or hardware actuators. Owner endpoints validate HMAC-SHA256 tokens and PBKDF2-salted passcodes.</li>
    <li><strong>Secret Vault Isolation:</strong> API keys (<code>Cloudflare</code>, <code>Groq</code>, <code>OpenAI</code>, <code>OpenRouter</code>, <code>Gemini</code>, <code>ElevenLabs</code>, <code>Fish Audio</code>, <code>KITTY Token</code>) are encrypted at rest via Fernet, masked in <code>GET /api/v1/settings</code>, and rejected from chat memory writes.</li>
    <li><strong>Optional Personal ESP32 Hardware:</strong> Hardware serial drivers remain strictly opt-in (<code>esp32_enabled: false</code> default) so everyday desktop/mobile users never encounter hardware errors, while personal builds validate strict bounded <code>SERVO,&lt;angle&gt;</code> and <code>BUZZ,&lt;0|1&gt;</code> commands.</li>
  </ul>

  <h2>7. Cross-Platform Packaging &amp; Release Pipelines</h2>
  <table>
    <tr>
      <th style="width:20%;">Platform</th>
      <th style="width:28%;">Packaging Artifacts</th>
      <th style="width:52%;">Build Mechanism</th>
    </tr>
    <tr>
      <td>Windows (.exe)</td>
      <td><code>packaging/windows/lisa_v1.spec</code><br/><code>scripts/build_windows.ps1</code></td>
      <td>PyInstaller standalone executable bundling Python, Qt6 WebEngine, FastAPI backend, stage assets, Kitty Corp video, and <code>lisa.ico</code>.</td>
    </tr>
    <tr>
      <td>Android (.apk)</td>
      <td><code>packaging/android/</code><br/><code>scripts/build_android.ps1</code></td>
      <td>Native Android AppCompat + <code>WebViewAssetLoader</code> APK hosting offline WebGL stage, microphone permissions, and bespoke <code>mipmap-*</code> launcher icons.</td>
    </tr>
    <tr>
      <td>macOS (.app)</td>
      <td><code>packaging/macos/lisa_macos.spec</code><br/><code>packaging/macos/build_macos_app.sh</code></td>
      <td>Universal macOS bundle spec (<code>LISA.app</code> + <code>lisa.icns</code>) built via <code>build_macos_app.sh</code> on macOS runners (<code>.github/workflows/release-v1.yml</code>).</td>
    </tr>
  </table>

  <h2>8. Multilingual Roadmap, Rollout &amp; Disclosures (KC-NOT-2026-003)</h2>
  <ul>
    <li><strong>Planned Language Targets (Pre-Release Roadmap):</strong> Hindi, English, Hinglish, Bengali, Marathi, Tamil, and Telugu alongside planned coding assistance, computer interaction, and authorised smart-home integrations under a planned freemium model (starting in India).</li>
    <li><strong>Pre-Release &amp; Closed Beta Disclosures:</strong> LISA is under active development; features, availability, specs, and pricing may change without launch or performance guarantees. Third-party services remain under their own licences, and no patents, registrations, certifications, trademarks, or statutory IP protections are claimed.</li>
  </ul>
</body>
</html>
"""


def generate_pdf() -> Path:
    app = QApplication.instance() or QApplication(sys.argv)
    _ = app

    win_fonts = Path(r"C:\Windows\Fonts")
    for fname in ("segoeui.ttf", "segoeuib.ttf", "consola.ttf", "arial.ttf", "arialbd.ttf"):
        fpath = win_fonts / fname
        if fpath.is_file():
            QFontDatabase.addApplicationFont(str(fpath))

    OUT_PDF.parent.mkdir(parents=True, exist_ok=True)
    writer = QPdfWriter(str(OUT_PDF))
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setPageMargins(QMarginsF(14, 14, 14, 14), QPageLayout.Unit.Millimeter)
    writer.setTitle("LISA V1.0.2 Full Architecture Blueprint — KITTY CORP")
    writer.setCreator("KITTY CORP / LISA V1.0.2 Architecture Generator")
    writer.setResolution(96)

    doc = QTextDocument()
    doc.setHtml(build_html())
    layout_rect = writer.pageLayout().paintRectPoints()
    doc.setPageSize(QSizeF(layout_rect.width(), layout_rect.height()))
    doc.print_(writer)

    print(f"Generated Architecture PDF: {OUT_PDF} ({OUT_PDF.stat().st_size} bytes)")
    return OUT_PDF


if __name__ == "__main__":
    generate_pdf()
