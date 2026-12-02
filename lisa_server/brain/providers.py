"""Configurable AI LLM provider clients (OpenAI-compat, OpenRouter, Gemini, Ollama) + offline fallback."""
from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx

from lisa_server.http_pool import get_http_client

logger = logging.getLogger(__name__)

_THINK_TAG_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


def _strip_reasoning_tags(text: str) -> str:
    return _THINK_TAG_RE.sub("", text or "").strip()


async def call_llm_provider(
    *,
    provider: str,
    model: str,
    messages: list[dict[str, str]],
    base_url: str = "",
    api_key: str = "",
    ollama_url: str = "http://127.0.0.1:11434",
    cloudflare_account_id: str = "",
    timeout: float = 15.0,
) -> str | None:
    """Invoke configured upstream LLM provider asynchronously; return None cleanly on failure."""
    prov = (provider or "offline").strip().lower()
    if prov == "offline":
        return None

    try:
        if prov in ("openai_compat", "openai", "openrouter", "groq", "cloudflare", "pollinations", "llm7", "anyapi"):
            url = (base_url or "").strip().rstrip("/")
            default_model = "gpt-4o-mini"
            if not url:
                if prov == "cloudflare":
                    acct = (cloudflare_account_id or "").strip()
                    if not acct or not api_key:
                        return None
                    url = f"https://api.cloudflare.com/client/v4/accounts/{acct}/ai/v1"
                    default_model = "@cf/meta/llama-3.3-70b-instruct-fp8-fast"
                elif prov == "pollinations":
                    url = "https://text.pollinations.ai/openai"
                    default_model = "openai-fast"
                elif prov == "llm7":
                    url = "https://api.llm7.io/v1"
                    default_model = "Qwen3.8-Flash"
                elif prov == "anyapi":
                    url = "https://anyapi.ai/api/v1"
                    default_model = "meta-llama/llama-3.3-70b-instruct"
                elif prov == "openrouter":
                    url = "https://openrouter.ai/api/v1"
                elif prov == "groq":
                    url = "https://api.groq.com/openai/v1"
                else:
                    url = "https://api.openai.com/v1"
            endpoint = url if url.endswith(("/chat/completions", "/openai")) else f"{url}/chat/completions"
            headers = {"Content-Type": "application/json"}
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"
            payload = {
                "model": (model or "").strip() or default_model,
                "messages": messages,
                "temperature": 0.9,
                "max_tokens": 360,
                "stream": False,
            }
            client = get_http_client()
            resp = await client.post(endpoint, headers=headers, json=payload, timeout=timeout)
            resp.raise_for_status()
            data = resp.json()
            raw_content = str(data["choices"][0]["message"]["content"])
            return _strip_reasoning_tags(raw_content) or None

        if prov == "ollama":
            endpoint = f"{ollama_url.rstrip('/')}/api/chat"
            payload = {"model": model or "llama3.2", "messages": messages, "stream": False}
            client = get_http_client()
            resp = await client.post(endpoint, json=payload, timeout=timeout)
            resp.raise_for_status()
            data = resp.json()
            return str(data.get("message", {}).get("content", "")).strip() or None

        if prov == "gemini" and api_key:
            mdl = model or "gemini-2.0-flash"
            endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{mdl}:generateContent"
            sys_txt = "\n".join(m["content"] for m in messages if m["role"] == "system")
            contents = [
                {"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
                for m in messages
                if m["role"] != "system"
            ]
            payload = {
                "systemInstruction": {"parts": [{"text": sys_txt}]},
                "contents": contents,
                "generationConfig": {"maxOutputTokens": 512},
            }
            client = get_http_client()
            resp = await client.post(endpoint, headers={"x-goog-api-key": api_key}, json=payload, timeout=timeout)
            resp.raise_for_status()
            data = resp.json()
            parts = data["candidates"][0]["content"]["parts"]
            return "".join(p.get("text", "") for p in parts if not p.get("thought")).strip() or None

    except Exception as exc:
        logger.warning("Upstream LLM provider %r failed (%s); using offline LISA brain.", prov, exc)
        return None

    return None
