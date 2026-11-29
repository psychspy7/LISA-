"""Configurable AI LLM provider clients (OpenAI-compat, OpenRouter, Gemini, Ollama) + offline fallback."""
from __future__ import annotations

import json
import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)


async def call_llm_provider(
    *,
    provider: str,
    model: str,
    messages: list[dict[str, str]],
    base_url: str = "",
    api_key: str = "",
    ollama_url: str = "http://127.0.0.1:11434",
    timeout: float = 15.0,
) -> str | None:
    """Invoke configured upstream LLM provider asynchronously; return None cleanly on failure."""
    prov = (provider or "offline").strip().lower()
    if prov == "offline":
        return None

    try:
        if prov in ("openai_compat", "openai", "openrouter", "groq"):
            url = (base_url or "").strip().rstrip("/")
            if not url:
                if prov == "openrouter":
                    url = "https://openrouter.ai/api/v1"
                elif prov == "groq":
                    url = "https://api.groq.com/openai/v1"
                else:
                    url = "https://api.openai.com/v1"
            endpoint = url if url.endswith("/chat/completions") else f"{url}/chat/completions"
            headers = {"Content-Type": "application/json"}
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"
            payload = {
                "model": model or "gpt-4o-mini",
                "messages": messages,
                "temperature": 0.8,
                "max_tokens": 512,
                "stream": False,
            }
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(endpoint, headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()
                return str(data["choices"][0]["message"]["content"]).strip()

        if prov == "ollama":
            endpoint = f"{ollama_url.rstrip('/')}/api/chat"
            payload = {"model": model or "llama3.2", "messages": messages, "stream": False}
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(endpoint, json=payload)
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
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(endpoint, headers={"x-goog-api-key": api_key}, json=payload)
                resp.raise_for_status()
                data = resp.json()
                parts = data["candidates"][0]["content"]["parts"]
                return "".join(p.get("text", "") for p in parts if not p.get("thought")).strip() or None

    except Exception as exc:
        logger.warning("Upstream LLM provider %r failed (%s); using offline LISA brain.", prov, exc)
        return None

    return None
