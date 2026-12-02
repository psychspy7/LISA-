/**
 * LISA Multi-Provider AI Routing System
 *
 * Default Priority: Groq -> Cloudflare Workers AI -> OpenRouter
 * Features:
 * - Configurable priority, enabled, and maintenance-disabled flags
 * - Retryable vs non-retryable error classification
 * - Bounded retries + exponential backoff with jitter
 * - Circuit breaker with intelligent recovery (anti-flapping)
 * - Context-window adaptation across providers
 * - Normalized response & error interface across Android, Windows, macOS
 * - Strict server-side credential isolation (env secrets or encrypted vault)
 */
import { decryptSecret } from "./auth.js";

const PROVIDER_CAPABILITIES = {
  groq: { maxContextTokens: 131072, supportsStreaming: true },
  cloudflare: { maxContextTokens: 24000, supportsStreaming: true },
  openrouter: { maxContextTokens: 128000, supportsStreaming: true },
};

export class ProviderError extends Error {
  constructor(message, { statusCode = 502, retryable = false, provider = "unknown", code = "PROVIDER_ERROR" } = {}) {
    super(message);
    this.statusCode = statusCode;
    this.retryable = retryable;
    this.provider = provider;
    this.code = code;
  }
}

export function isRetryableHttpStatus(status) {
  return status === 408 || status === 429 || (status >= 500 && status <= 599);
}

export function adaptMessagesForContext(messages, maxContextTokens = 24000, maxOutputTokens = 1024) {
  const budgetChars = Math.max(2000, (maxContextTokens - maxOutputTokens - 512) * 3);
  const sys = messages.filter((m) => m.role === "system");
  const rest = messages.filter((m) => m.role !== "system");

  let used = sys.reduce((acc, m) => acc + String(m.content || "").length, 0);
  const kept = [];
  for (let i = rest.length - 1; i >= 0; i -= 1) {
    const len = String(rest[i].content || "").length;
    if (kept.length > 0 && used + len > budgetChars) break;
    kept.unshift(rest[i]);
    used += len;
  }
  return [...sys, ...kept];
}

async function resolveProviderKey(providerCfg, env) {
  if (providerCfg.encrypted_api_key && env.VAULT_MASTER_KEY) {
    const decKey = await decryptSecret(providerCfg.encrypted_api_key, env.VAULT_MASTER_KEY);
    if (decKey) return decKey;
  }
  if (providerCfg.provider_name === "groq") return String(env.GROQ_API_KEY || "").trim();
  if (providerCfg.provider_name === "cloudflare") return String(env.CLOUDFLARE_API_TOKEN || "").trim();
  if (providerCfg.provider_name === "openrouter") return String(env.OPENROUTER_API_KEY || "").trim();
  return "";
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function fetchWithTimeout(url, options, timeoutMs, fetchImpl = fetch) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), Math.max(1000, timeoutMs || 15000));
  try {
    return await fetchImpl(url, { ...options, signal: controller.signal });
  } catch (err) {
    if (err?.name === "AbortError") {
      throw new ProviderError(`Provider timed out after ${timeoutMs}ms`, { statusCode: 504, retryable: true, code: "TIMEOUT" });
    }
    throw new ProviderError(err?.message || "Network connection error", { statusCode: 502, retryable: true, code: "NETWORK_ERROR" });
  } finally {
    clearTimeout(timer);
  }
}

export async function invokeSingleProvider(providerCfg, { messages, temperature, maxTokens, env, fetchImpl = fetch }) {
  const name = providerCfg.provider_name;
  const params = providerCfg.extra_params || {};
  const effTemp = Number.isFinite(Number(temperature)) ? Number(temperature) : Number(params.temperature ?? 0.7);
  const effMaxTokens = Number.isFinite(Number(maxTokens)) ? Number(maxTokens) : Number(params.max_tokens ?? 1024);
  const cap = PROVIDER_CAPABILITIES[name] || { maxContextTokens: 16384 };
  const adaptedMessages = adaptMessagesForContext(messages, Number(params.context_window || cap.maxContextTokens), effMaxTokens);
  const timeoutMs = Number(providerCfg.timeout_ms || 15000);
  const model = providerCfg.model_id;

  const t0 = Date.now();
  if (name === "cloudflare") {
    if (env.AI && typeof env.AI.run === "function") {
      try {
        const res = await env.AI.run(model, {
          messages: adaptedMessages,
          temperature: effTemp,
          max_tokens: effMaxTokens,
          stream: false,
        });
        const text = String(res?.response || res?.result?.response || res?.choices?.[0]?.message?.content || "").trim();
        if (!text) throw new ProviderError("Empty Cloudflare AI response", { statusCode: 502, retryable: true, provider: name });
        return {
          text,
          model,
          provider: name,
          finishReason: "stop",
          usage: {
            prompt_tokens: Number(res?.usage?.prompt_tokens || 0),
            completion_tokens: Number(res?.usage?.completion_tokens || 0),
            total_tokens: Number(res?.usage?.total_tokens || 0),
          },
          latencyMs: Date.now() - t0,
        };
      } catch (err) {
        if (err instanceof ProviderError) throw err;
        throw new ProviderError(err?.message || "Cloudflare Workers AI failure", { statusCode: 502, retryable: true, provider: name });
      }
    }
    const cfToken = await resolveProviderKey(providerCfg, env);
    const acctId = String(env.CLOUDFLARE_ACCOUNT_ID || "").trim();
    if (!cfToken || !acctId) {
      throw new ProviderError("Cloudflare Workers AI binding/credentials not configured", {
        statusCode: 503,
        retryable: true,
        provider: name,
        code: "NOT_CONFIGURED",
      });
    }
    const resp = await fetchWithTimeout(
      `https://api.cloudflare.com/client/v4/accounts/${acctId}/ai/v1/chat/completions`,
      {
        method: "POST",
        headers: { Authorization: `Bearer ${cfToken}`, "Content-Type": "application/json" },
        body: JSON.stringify({ model, messages: adaptedMessages, temperature: effTemp, max_tokens: effMaxTokens, stream: false }),
      },
      timeoutMs,
      fetchImpl
    );
    if (!resp.ok) {
      const errBody = await resp.text().catch(() => "");
      throw new ProviderError(`Cloudflare HTTP ${resp.status}: ${errBody.slice(0, 180)}`, {
        statusCode: resp.status,
        retryable: isRetryableHttpStatus(resp.status),
        provider: name,
        code: resp.status === 401 || resp.status === 403 ? "PROVIDER_AUTH_ERROR" : "PROVIDER_ERROR",
      });
    }
    const data = await resp.json();
    return {
      text: String(data?.choices?.[0]?.message?.content || "").trim(),
      model: data?.model || model,
      provider: name,
      finishReason: data?.choices?.[0]?.finish_reason || "stop",
      usage: data?.usage || { prompt_tokens: 0, completion_tokens: 0, total_tokens: 0 },
      latencyMs: Date.now() - t0,
    };
  }

  const apiKey = await resolveProviderKey(providerCfg, env);
  if (!apiKey) {
    throw new ProviderError(`${name} API key is not configured`, {
      statusCode: 503,
      retryable: true,
      provider: name,
      code: "NOT_CONFIGURED",
    });
  }

  const endpoint =
    name === "groq"
      ? "https://api.groq.com/openai/v1/chat/completions"
      : "https://openrouter.ai/api/v1/chat/completions";

  const headers = {
    Authorization: `Bearer ${apiKey}`,
    "Content-Type": "application/json",
  };
  if (name === "openrouter") {
    headers["HTTP-Referer"] = "https://kittycorp.vercel.app";
    headers["X-Title"] = "LISA Beta";
  }

  const resp = await fetchWithTimeout(
    endpoint,
    {
      method: "POST",
      headers,
      body: JSON.stringify({
        model,
        messages: adaptedMessages,
        temperature: effTemp,
        max_tokens: effMaxTokens,
        stream: false,
      }),
    },
    timeoutMs,
    fetchImpl
  );

  if (!resp.ok) {
    const errBody = await resp.text().catch(() => "");
    throw new ProviderError(`${name} HTTP ${resp.status}: ${errBody.slice(0, 180)}`, {
      statusCode: resp.status,
      retryable: isRetryableHttpStatus(resp.status),
      provider: name,
      code: resp.status === 401 || resp.status === 403 ? "PROVIDER_AUTH_ERROR" : "PROVIDER_ERROR",
    });
  }
  const data = await resp.json();
  const text = String(data?.choices?.[0]?.message?.content || "").trim();
  if (!text) {
    throw new ProviderError(`${name} returned empty completion`, { statusCode: 502, retryable: true, provider: name });
  }
  return {
    text,
    model: data?.model || model,
    provider: name,
    finishReason: data?.choices?.[0]?.finish_reason || "stop",
    usage: {
      prompt_tokens: Number(data?.usage?.prompt_tokens || 0),
      completion_tokens: Number(data?.usage?.completion_tokens || 0),
      total_tokens: Number(data?.usage?.total_tokens || 0),
    },
    latencyMs: Date.now() - t0,
  };
}

export class MultiProviderRouter {
  constructor(store, { fetchImpl = fetch } = {}) {
    this.store = store;
    this.fetchImpl = fetchImpl;
  }

  isCircuitOpen(providerCfg) {
    if (providerCfg.maintenance_disabled || !providerCfg.enabled) return true;
    if (providerCfg.health_status === "open" && providerCfg.circuit_open_until) {
      const openUntilMs = Date.parse(providerCfg.circuit_open_until);
      if (Number.isFinite(openUntilMs) && Date.now() < openUntilMs) {
        return true;
      }
    }
    return false;
  }

  async routeChat({ messages, temperature, maxTokens, env }) {
    const allProviders = (await this.store.getProviders()).slice().sort((a, b) => a.priority - b.priority);
    const activeCandidates = allProviders.filter((p) => !this.isCircuitOpen(p));
    if (activeCandidates.length === 0) {
      throw new ProviderError("All AI providers are disabled, in maintenance, or circuit-open.", {
        statusCode: 503,
        retryable: false,
        code: "NO_PROVIDERS_AVAILABLE",
      });
    }

    const attempts = [];
    let prevFailedProvider = null;

    for (let idx = 0; idx < activeCandidates.length; idx += 1) {
      const p = activeCandidates[idx];
      const maxRetries = Math.min(3, Math.max(0, Number(p.max_retries ?? 1)));
      let lastErr = null;

      for (let attempt = 0; attempt <= maxRetries; attempt += 1) {
        if (attempt > 0) {
          const jitter = Math.floor(Math.random() * 80);
          await sleep(Math.min(1200, 150 * Math.pow(2, attempt - 1) + jitter));
        }
        try {
          const res = await invokeSingleProvider(p, {
            messages,
            temperature,
            maxTokens,
            env,
            fetchImpl: this.fetchImpl,
          });
          await this.store.recordProviderMetrics(p.provider_name, {
            success: true,
            latencyMs: res.latencyMs,
            promptTokens: res.usage.prompt_tokens,
            completionTokens: res.usage.completion_tokens,
            failover: Boolean(prevFailedProvider),
          });
          // Intelligent recovery: reset circuit on clean response
          if (p.consecutive_failures > 0 || p.health_status !== "healthy") {
            await this.store.updateProvider(p.provider_name, {
              health_status: "healthy",
              consecutive_failures: 0,
              circuit_open_until: null,
              last_error: null,
              last_checked_at: new Date().toISOString(),
            });
          } else {
            await this.store.updateProvider(p.provider_name, { last_checked_at: new Date().toISOString() });
          }

          if (prevFailedProvider) {
            await this.store.recordFailoverEvent({
              from_provider: prevFailedProvider,
              to_provider: p.provider_name,
              reason: attempts[attempts.length - 1]?.error || "Upstream error",
              status_code: attempts[attempts.length - 1]?.statusCode || 502,
              latency_ms: res.latencyMs,
            });
          }

          return {
            ...res,
            failoverUsed: Boolean(prevFailedProvider),
            attempts,
          };
        } catch (err) {
          lastErr = err instanceof ProviderError ? err : new ProviderError(err?.message || "Unknown failure", { provider: p.provider_name, retryable: true });
          attempts.push({ provider: p.provider_name, attempt, statusCode: lastErr.statusCode, retryable: lastErr.retryable, error: lastErr.message });
          if (!lastErr.retryable) break;
        }
      }

      // Record failure & evaluate circuit breaker
      await this.store.recordProviderMetrics(p.provider_name, { success: false, latencyMs: 0 });
      const nextFails = Number(p.consecutive_failures || 0) + 1;
      const threshold = Math.max(1, Number(p.circuit_threshold || 3));
      const cooldownMs = Math.max(5000, Number(p.circuit_cooldown_ms || 60000));
      const tripped = nextFails >= threshold;
      await this.store.updateProvider(p.provider_name, {
        consecutive_failures: nextFails,
        health_status: tripped ? "open" : "degraded",
        circuit_open_until: tripped ? new Date(Date.now() + cooldownMs).toISOString() : null,
        last_error: lastErr?.message || "Failed",
        last_checked_at: new Date().toISOString(),
      });

      if (!lastErr?.retryable) {
        // Non-retryable client/auth error: do not silently mask invalid requests unless next fallback is specifically needed for NOT_CONFIGURED
        if (lastErr?.code !== "NOT_CONFIGURED") {
          throw lastErr;
        }
      }
      prevFailedProvider = p.provider_name;
    }

    const last = attempts[attempts.length - 1];
    throw new ProviderError(`All enabled AI providers failed (${last?.error || "unavailable"}).`, {
      statusCode: last?.statusCode || 503,
      retryable: false,
      code: "ALL_PROVIDERS_FAILED",
    });
  }

  async testConnection(providerName, env) {
    const providers = await this.store.getProviders();
    const target = providers.find((p) => p.provider_name === providerName);
    if (!target) throw new Error(`Unknown provider: ${providerName}`);
    try {
      const res = await invokeSingleProvider(target, {
        messages: [{ role: "user", content: "Reply with OK." }],
        temperature: 0,
        maxTokens: 16,
        env,
        fetchImpl: this.fetchImpl,
      });
      await this.store.updateProvider(providerName, {
        health_status: target.maintenance_disabled ? "maintenance" : "healthy",
        consecutive_failures: 0,
        circuit_open_until: null,
        last_error: null,
        last_checked_at: new Date().toISOString(),
      });
      return { ok: true, provider: providerName, model: res.model, latencyMs: res.latencyMs, preview: res.text.slice(0, 64) };
    } catch (err) {
      await this.store.updateProvider(providerName, {
        health_status: target.maintenance_disabled ? "maintenance" : "degraded",
        last_error: err.message,
        last_checked_at: new Date().toISOString(),
      });
      return { ok: false, provider: providerName, error: err.message, statusCode: err.statusCode || 502 };
    }
  }
}
