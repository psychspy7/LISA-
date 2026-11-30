/**
 * LISA V1.0.2 + KITTY AI Unified Cloudflare Worker Gateway.
 *
 * Self-contained edge gateway ported & streamlined from KITTY.AI-v2 architecture so
 * mobile APK / Web / Desktop clients can optionally run serverless edge AI via
 * Cloudflare Workers AI, Groq, Gemini, or OpenRouter using `POST /api/chat` (SSE).
 */

const ALLOWED_HEADERS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
  "Access-Control-Allow-Headers": "Content-Type, Authorization",
};

function json(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json", "Cache-Control": "no-store", ...ALLOWED_HEADERS },
  });
}

function unauthorized() {
  return json({ error: "Unauthorized gateway token." }, 401);
}

function authorize(request, env) {
  const expected = (env.GATEWAY_BEARER_TOKEN || "").trim();
  if (!expected) return true;
  const auth = request.headers.get("Authorization") || "";
  return auth === `Bearer ${expected}`;
}

export default {
  async fetch(request, env) {
    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: ALLOWED_HEADERS });
    }

    const url = new URL(request.url);
    if (url.pathname === "/api/health" && request.method === "GET") {
      return json({
        status: "ok",
        service: "lisa-v1-kitty-gateway",
        version: "1.0.2",
        workers_ai: Boolean(env.AI),
      });
    }

    if (url.pathname === "/api/chat" && request.method === "POST") {
      if (!authorize(request, env)) return unauthorized();
      if (!env.AI) return json({ error: "Cloudflare AI binding missing." }, 503);

      let body;
      try {
        body = await request.json();
      } catch {
        return json({ error: "Invalid JSON payload." }, 400);
      }

      const rawMessages = Array.isArray(body.messages) ? body.messages : [];
      const userMessage = String(body.message || body.prompt || "").trim();
      const devSys = String(body?.devConfig?.systemPrompt || "").trim();

      const messages = [];
      if (devSys) messages.push({ role: "system", content: devSys });
      for (const item of rawMessages.slice(-14)) {
        if (item && typeof item.role === "string" && typeof item.content === "string") {
          messages.push({ role: item.role, content: item.content });
        }
      }
      if (userMessage && (!messages.length || messages[messages.length - 1].content !== userMessage)) {
        messages.push({ role: "user", content: userMessage });
      }
      if (!messages.length) return json({ error: "No message supplied." }, 400);

      const model =
        String(body?.devConfig?.model || env.DEFAULT_CF_MODEL || "@cf/meta/llama-3.1-8b-instruct-fp8").trim();

      const stream = await env.AI.run(model, { messages, stream: true, max_tokens: 700 });
      return new Response(stream, {
        status: 200,
        headers: {
          "Content-Type": "text/event-stream; charset=utf-8",
          "Cache-Control": "no-store",
          ...ALLOWED_HEADERS,
        },
      });
    }

    return json({ error: "Route not found" }, 404);
  },
};
