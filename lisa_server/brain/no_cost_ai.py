"""Parser & curated provider registry for `zebbern/no-cost-ai` (MIT) free AI directory."""
from __future__ import annotations

from pathlib import Path
import re
import sys
from typing import Any

_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
_CODE_RE = re.compile(r"`([^`]+)`")

FEATURED_FREE_PRESETS: list[dict[str, Any]] = [
    {
        "id": "pollinations",
        "name": "Pollinations AI (Zero-Key Free)",
        "provider": "pollinations",
        "base_url": "https://text.pollinations.ai/openai",
        "default_model": "openai-fast",
        "requires_key": False,
        "limits": "Anonymous free tier · no signup required",
        "source": "no-cost-ai",
    },
    {
        "id": "llm7",
        "name": "llm7.io (Free API)",
        "provider": "llm7",
        "base_url": "https://api.llm7.io/v1",
        "default_model": "Qwen3.8-Flash",
        "requires_key": True,
        "limits": "Free API key at llm7.io · OpenAI-compatible",
        "source": "no-cost-ai",
    },
    {
        "id": "anyapi",
        "name": "AnyAPI (200 req/day Free)",
        "provider": "anyapi",
        "base_url": "https://anyapi.ai/api/v1",
        "default_model": "meta-llama/llama-3.3-70b-instruct",
        "requires_key": True,
        "limits": "20 req/min · 200 req/day · no credit card",
        "source": "no-cost-ai",
    },
    {
        "id": "groq",
        "name": "Groq Cloud (Ultra-Fast Free Tier)",
        "provider": "groq",
        "base_url": "https://api.groq.com/openai/v1",
        "default_model": "llama-3.3-70b-versatile",
        "requires_key": True,
        "limits": "30 req/min · 40k tokens/min free developer tier",
        "source": "no-cost-ai",
    },
]


def _find_readme_path() -> Path | None:
    roots = [
        Path(__file__).resolve().parents[2],
        Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2])),
    ]
    for root in roots:
        cand = root / "no-cost-ai" / "README.md"
        if cand.is_file():
            return cand
    return None


def _clean_cell(raw: str) -> str:
    txt = _CODE_RE.sub(r"\1", raw or "")
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt


def get_no_cost_ai_catalog(max_per_section: int = 25) -> dict[str, Any]:
    """Parse local cloned `no-cost-ai/README.md` into structured, UI-safe directory items."""
    readme = _find_readme_path()
    services: list[dict[str, str]] = []
    if readme is not None:
        section = "General"
        auth_group = "No Signup Required"
        for line in readme.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = line.strip()
            if s.startswith("## "):
                heading = s[3:].strip()
                if "Signup Required" in heading:
                    auth_group = "Signup Required"
                elif "No Signup" in heading:
                    auth_group = "No Signup Required"
                section = heading
                continue
            if s.startswith("### "):
                section = s[4:].strip()
                continue
            if not s.startswith("|") or s.startswith("| ---") or s.startswith("| Link"):
                continue
            cols = [c.strip() for c in s.strip("|").split("|")]
            if len(cols) < 3:
                continue
            m_link = _LINK_RE.search(cols[0])
            if not m_link:
                continue
            label = m_link.group(1).strip()
            url = m_link.group(2).strip()
            if not url.startswith(("https://", "http://")):
                continue
            services.append(
                {
                    "name": label[:80],
                    "url": url,
                    "category": section[:40],
                    "auth": auth_group,
                    "models": _clean_cell(cols[1])[:160],
                    "limits": _clean_cell(cols[2])[:140],
                }
            )

    counts: dict[str, int] = {}
    capped: list[dict[str, str]] = []
    for item in services:
        k = f"{item['auth']}:{item['category']}"
        counts[k] = counts.get(k, 0) + 1
        if counts[k] <= max_per_section:
            capped.append(item)

    return {
        "source": "https://github.com/zebbern/no-cost-ai",
        "license": "MIT",
        "total_indexed": len(capped),
        "presets": FEATURED_FREE_PRESETS,
        "services": capped,
    }
