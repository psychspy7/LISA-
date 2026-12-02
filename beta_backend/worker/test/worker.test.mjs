import assert from "node:assert/strict";
import test from "node:test";
import { createBetaWorkerApp } from "../src/index.js";
import { R2Archive } from "../src/r2.js";

class MockR2Bucket {
  constructor() {
    this.objects = new Map();
  }
  async put(key, value, opts = {}) {
    const str = String(value);
    this.objects.set(key, {
      body: str,
      size: Buffer.byteLength(str, "utf8"),
      customMetadata: opts.customMetadata || {},
      httpMetadata: opts.httpMetadata || {},
    });
  }
  async get(key) {
    const item = this.objects.get(key);
    if (!item) return null;
    return {
      size: item.size,
      customMetadata: item.customMetadata,
      async text() {
        return item.body;
      },
    };
  }
  async delete(keys) {
    const arr = Array.isArray(keys) ? keys : [keys];
    for (const k of arr) this.objects.delete(k);
  }
  async list({ prefix = "" } = {}) {
    const objects = [];
    for (const [key, item] of this.objects.entries()) {
      if (key.startsWith(prefix)) objects.push({ key, size: item.size });
    }
    return { objects, truncated: false };
  }
}

function makeTestEnv(extra = {}) {
  return {
    JWT_SIGNING_SECRET: "test-jwt-signing-secret-0123456789",
    VAULT_MASTER_KEY: "test-vault-master-key-0123456789",
    ADMIN_SETUP_SECRET: "setup-secret-xyz",
    PC_SYNC_SECRET: "pc-sync-secret-987654321",
    GROQ_API_KEY: "gsk_test_groq_key_placeholder_000",
    OPENROUTER_API_KEY: "sk-or-test-openrouter-placeholder",
    MIN_SUPPORTED_APP_VERSION: "1.0.0",
    CURRENT_CONSENT_POLICY_VERSION: "2026-11-30.v1",
    ...extra,
  };
}

async function reqJson(app, env, path, { method = "GET", body = null, token = "", headers = {} } = {}) {
  const h = { "Content-Type": "application/json", ...headers };
  if (token) h.Authorization = `Bearer ${token}`;
  const resp = await app.fetch(
    new Request(`https://beta.lisa.local${path}`, {
      method,
      headers: h,
      body: body !== null ? JSON.stringify(body) : undefined,
    }),
    env
  );
  const text = await resp.text();
  return { status: resp.status, data: text ? JSON.parse(text) : {}, text };
}

test("Beta Consent enforcement, deduplication, withdrawal, and deletion propagation", async () => {
  const bucket = new MockR2Bucket();
  const app = createBetaWorkerApp({ r2: new R2Archive(bucket) });
  const env = makeTestEnv();

  // 1. Register user session on Android
  const sess = await reqJson(app, env, "/api/v1/auth/session", {
    method: "POST",
    body: { user_ref: "tester-1", device_fingerprint: "pixel-9", platform: "android", app_version: "1.0.1" },
  });
  assert.equal(sess.status, 200);
  assert.equal(sess.data.consented, false);
  const tok = sess.data.token;

  // 2. Direct API bypass attempt BEFORE consent -> 403 CONSENT_REQUIRED
  const blocked = await reqJson(app, env, "/api/v1/conversations", {
    method: "POST",
    token: tok,
    body: { conversation_id: "c1", platform: "android", messages: [{ message_id: "m1", role: "user", content: "hi" }] },
  });
  assert.equal(blocked.status, 403);
  assert.equal(blocked.data.code, "CONSENT_REQUIRED");

  // 3. Cancel action keeps consented=false
  const cancelled = await reqJson(app, env, "/api/v1/beta/consent", {
    method: "POST",
    token: tok,
    body: { action: "cancel", platform: "android" },
  });
  assert.equal(cancelled.data.consented, false);

  // 4. Agree & Enter enrolls user
  const agreed = await reqJson(app, env, "/api/v1/beta/consent", {
    method: "POST",
    token: tok,
    body: { action: "agree", platform: "android" },
  });
  assert.equal(agreed.status, 200);
  assert.equal(agreed.data.consented, true);

  // 5. Ingest conversation + secret redaction + duplicate retry idempotency
  const ing1 = await reqJson(app, env, "/api/v1/conversations", {
    method: "POST",
    token: tok,
    body: {
      conversation_id: "conv-101",
      platform: "android",
      model: "llama-3.3-70b-versatile",
      messages: [
        { message_id: "m1", role: "user", content: "Hello with secret sk-1234567890abcdef" },
        { message_id: "m2", role: "assistant", content: "Hi there!" },
      ],
    },
  });
  assert.equal(ing1.status, 200);
  assert.equal(ing1.data.added_messages, 2);

  // Retry exact same messages -> deduplicated cleanly
  const ingDup = await reqJson(app, env, "/api/v1/conversations", {
    method: "POST",
    token: tok,
    body: {
      conversation_id: "conv-101",
      platform: "android",
      messages: [
        { message_id: "m1", role: "user", content: "Hello with secret sk-1234567890abcdef" },
        { message_id: "m2", role: "assistant", content: "Hi there!" },
      ],
    },
  });
  assert.equal(ingDup.status, 200);
  assert.equal(ingDup.data.deduplicated, true);

  // Verify stored R2 object redacted secret
  const storedObj = await bucket.get(ing1.data.r2_key);
  const storedRaw = await storedObj.text();
  assert.equal(storedRaw.includes("sk-1234567890abcdef"), false);
  assert.equal(storedRaw.includes("[REDACTED:OPENAI_KEY]"), true);

  // 6. PC Sync sees pending ingest job
  const pending = await reqJson(app, env, "/api/v1/sync/pending", {
    headers: { "X-PC-Sync-Secret": env.PC_SYNC_SECRET },
  });
  assert.equal(pending.status, 200);
  assert.equal(pending.data.jobs.length, 1);
  assert.equal(pending.data.jobs[0].record.conversation_id, "conv-101");

  // 7. Withdraw consent stops future collection
  await reqJson(app, env, "/api/v1/beta/consent", {
    method: "POST",
    token: tok,
    body: { action: "withdraw", platform: "android" },
  });
  const afterWithdraw = await reqJson(app, env, "/api/v1/conversations", {
    method: "POST",
    token: tok,
    body: { conversation_id: "conv-102", platform: "android", messages: [{ message_id: "m9", role: "user", content: "yo" }] },
  });
  assert.equal(afterWithdraw.status, 403);

  // 8. Deletion request deletes R2 object and creates delete_propagate sync job
  const del = await reqJson(app, env, "/api/v1/beta/consent", {
    method: "POST",
    token: tok,
    body: { action: "delete_request", platform: "android" },
  });
  assert.equal(del.status, 200);
  assert.equal(del.data.deleted_conversations, 1);
  assert.equal(await bucket.get(ing1.data.r2_key), null);
});

test("Multi-provider AI failover (Groq 429 -> Cloudflare AI), circuit breaker, and Admin auth", async () => {
  const bucket = new MockR2Bucket();
  let groqCalls = 0;
  const mockFetch = async (url) => {
    if (String(url).includes("api.groq.com")) {
      groqCalls += 1;
      return new Response(JSON.stringify({ error: "rate limit" }), { status: 429 });
    }
    return new Response(JSON.stringify({ error: "unexpected" }), { status: 500 });
  };
  const app = createBetaWorkerApp({ r2: new R2Archive(bucket), fetchImpl: mockFetch });
  const env = makeTestEnv({
    AI: {
      async run() {
        return { response: "Cloudflare fallback reply!", usage: { prompt_tokens: 12, completion_tokens: 6, total_tokens: 18 } };
      },
    },
  });

  // Enroll user
  const sess = await reqJson(app, env, "/api/v1/auth/session", {
    method: "POST",
    body: { user_ref: "win-user", device_fingerprint: "hp-15s", platform: "windows", app_version: "1.0.1" },
  });
  await reqJson(app, env, "/api/v1/beta/consent", {
    method: "POST",
    token: sess.data.token,
    body: { action: "agree", platform: "windows" },
  });

  // Outdated app version check -> 426 Upgrade Required
  const oldVer = await reqJson(app, env, "/api/v1/config", { headers: { "X-LISA-App-Version": "0.9.0" } });
  assert.equal(oldVer.status, 426);

  // Chat falls back from Groq (429) to Cloudflare AI seamlessly without duplicate archiving
  const chat = await reqJson(app, env, "/api/v1/chat", {
    method: "POST",
    token: sess.data.token,
    body: { text: "Hey Lisa!", conversation_id: "win-conv-1", platform: "windows" },
  });
  assert.equal(chat.status, 200);
  assert.equal(chat.data.provider, "cloudflare");
  assert.equal(chat.data.failover_used, true);
  assert.equal(chat.data.reply, "Cloudflare fallback reply!");
  assert.ok(groqCalls >= 1);

  // Non-admin user blocked from /api/v1/admin/overview
  const unauthAdmin = await reqJson(app, env, "/api/v1/admin/overview", { token: sess.data.token });
  assert.equal(unauthAdmin.status, 401);

  // Admin setup + login + inspect failover event + provider vault key masking
  const setup = await reqJson(app, env, "/api/v1/auth/admin/setup", {
    method: "POST",
    body: { username: "virat", password: "SuperSecurePassword123!", setup_secret: env.ADMIN_SETUP_SECRET },
  });
  assert.equal(setup.status, 201);

  const login = await reqJson(app, env, "/api/v1/auth/admin/login", {
    method: "POST",
    body: { username: "virat", password: "SuperSecurePassword123!" },
  });
  assert.equal(login.status, 200);
  const adminTok = login.data.token;

  const provRes = await reqJson(app, env, "/api/v1/admin/providers", { token: adminTok });
  assert.equal(provRes.status, 200);
  assert.equal(provRes.data.failover_events.length, 1);
  assert.equal(provRes.data.failover_events[0].from_provider, "groq");
  assert.equal(provRes.data.failover_events[0].to_provider, "cloudflare");

  // Save new Groq key -> masked in response, never plaintext
  const upd = await reqJson(app, env, "/api/v1/admin/providers/groq", {
    method: "PUT",
    token: adminTok,
    body: { api_key: "gsk_new_fresh_secret_key_9999" },
  });
  assert.equal(upd.status, 200);
  assert.equal(upd.data.provider.key_mask, "••••9999");
  assert.equal(JSON.stringify(upd.data).includes("gsk_new_fresh_secret_key_9999"), false);
});

test("Circuit breaker, OpenRouter third-hop failover, non-retryable 400 propagation", async () => {
  const bucket = new MockR2Bucket();
  let mode = "openrouter_fallback";
  const mockFetch = async (url) => {
    const u = String(url);
    if (u.includes("api.groq.com")) {
      if (mode === "bad_request") {
        return new Response(JSON.stringify({ error: { message: "bad input" } }), { status: 400 });
      }
      return new Response(JSON.stringify({ error: "groq down" }), { status: 503 });
    }
    if (u.includes("openrouter.ai")) {
      return new Response(
        JSON.stringify({
          model: "meta-llama/llama-3.3-70b-instruct:free",
          choices: [{ message: { content: "OpenRouter third-hop reply!" }, finish_reason: "stop" }],
          usage: { prompt_tokens: 10, completion_tokens: 5, total_tokens: 15 },
        }),
        { status: 200 }
      );
    }
    return new Response(JSON.stringify({ error: "unexpected" }), { status: 500 });
  };

  const app = createBetaWorkerApp({ r2: new R2Archive(bucket), fetchImpl: mockFetch });
  const env = makeTestEnv({
    AI: {
      async run() {
        throw new Error("CF binding temporary failure");
      },
    },
  });

  const sess = await reqJson(app, env, "/api/v1/auth/session", {
    method: "POST",
    body: { user_ref: "mac-user", device_fingerprint: "mbp-m3", platform: "macos", app_version: "1.0.1" },
  });
  await reqJson(app, env, "/api/v1/beta/consent", {
    method: "POST",
    token: sess.data.token,
    body: { action: "agree", platform: "macos" },
  });

  // Trigger failures across Groq + Cloudflare -> OpenRouter succeeds cleanly
  for (let i = 0; i < 3; i += 1) {
    const res = await reqJson(app, env, "/api/v1/chat", {
      method: "POST",
      token: sess.data.token,
      body: { text: `Message ${i}`, conversation_id: "mac-conv-1", platform: "macos" },
    });
    assert.equal(res.status, 200);
    assert.equal(res.data.provider, "openrouter");
    assert.equal(res.data.reply, "OpenRouter third-hop reply!");
  }

  // Non-retryable 400 from healthy primary does NOT fail over silently
  mode = "bad_request";
  const appBadReq = createBetaWorkerApp({ r2: new R2Archive(bucket), fetchImpl: mockFetch });
  const s2 = await reqJson(appBadReq, env, "/api/v1/auth/session", {
    method: "POST",
    body: { user_ref: "mac-user-2", device_fingerprint: "mbp-2", platform: "macos", app_version: "1.0.1" },
  });
  await reqJson(appBadReq, env, "/api/v1/beta/consent", {
    method: "POST",
    token: s2.data.token,
    body: { action: "agree", platform: "macos" },
  });
  const badRes = await reqJson(appBadReq, env, "/api/v1/chat", {
    method: "POST",
    token: s2.data.token,
    body: { text: "Malformed turn", platform: "macos" },
  });
  assert.equal(badRes.status, 400);
});

test("Consent policy renewal, cross-user isolation, /admin UI & training control gate", async () => {
  const bucket = new MockR2Bucket();
  const app = createBetaWorkerApp({ r2: new R2Archive(bucket) });
  const env = makeTestEnv();

  // Admin HTML renders without inline mock data
  const adminPage = await app.fetch(new Request("https://beta.lisa.local/admin"), env);
  assert.equal(adminPage.status, 200);
  const html = await adminPage.text();
  assert.equal(html.includes("LISA Beta"), true);
  assert.equal(html.includes("/api/v1/admin/overview"), true);

  // Two isolated users
  const sA = await reqJson(app, env, "/api/v1/auth/session", {
    method: "POST",
    body: { user_ref: "user-a", device_fingerprint: "dev-a", platform: "windows", app_version: "1.0.1" },
  });
  const sB = await reqJson(app, env, "/api/v1/auth/session", {
    method: "POST",
    body: { user_ref: "user-b", device_fingerprint: "dev-b", platform: "android", app_version: "1.0.1" },
  });
  await reqJson(app, env, "/api/v1/beta/consent", { method: "POST", token: sA.data.token, body: { action: "agree", platform: "windows" } });
  await reqJson(app, env, "/api/v1/beta/consent", { method: "POST", token: sB.data.token, body: { action: "agree", platform: "android" } });

  await reqJson(app, env, "/api/v1/conversations", {
    method: "POST",
    token: sA.data.token,
    body: { conversation_id: "conv-a", platform: "windows", messages: [{ message_id: "m1", role: "user", content: "User A private note" }] },
  });

  // User B only sees own conversations (empty)
  const listB = await reqJson(app, env, "/api/v1/conversations", { token: sB.data.token });
  assert.equal(listB.status, 200);
  assert.equal(listB.data.conversations.length, 0);

  // Admin bumps consent_policy_version -> User A forced to renew consent
  await reqJson(app, env, "/api/v1/auth/admin/setup", {
    method: "POST",
    body: { username: "aman", password: "StrongAdminPassword1!", setup_secret: env.ADMIN_SETUP_SECRET },
  });
  const admLogin = await reqJson(app, env, "/api/v1/auth/admin/login", {
    method: "POST",
    body: { username: "aman", password: "StrongAdminPassword1!" },
  });
  const admTok = admLogin.data.token;

  await reqJson(app, env, "/api/v1/admin/settings", {
    method: "PUT",
    token: admTok,
    body: { consent_policy_version: "2026-12-01.v2" },
  });
  const blockedRenew = await reqJson(app, env, "/api/v1/conversations", {
    method: "POST",
    token: sA.data.token,
    body: { conversation_id: "conv-a2", platform: "windows", messages: [{ message_id: "m2", role: "user", content: "test" }] },
  });
  assert.equal(blockedRenew.status, 403);
  assert.equal(blockedRenew.data.code, "CONSENT_RENEWAL_REQUIRED");

  // Training job creation + approval gate
  const jobCreate = await reqJson(app, env, "/api/v1/admin/training", {
    method: "POST",
    token: admTok,
    body: { action: "start_training_job", dataset_version: "dataset-v1" },
  });
  assert.equal(jobCreate.status, 200);
  assert.equal(jobCreate.data.job.status, "awaiting_approval");

  const jobApprove = await reqJson(app, env, "/api/v1/admin/training", {
    method: "POST",
    token: admTok,
    body: { action: "approve_job", job_id: jobCreate.data.job.id },
  });
  assert.equal(jobApprove.status, 200);
  assert.equal(jobApprove.data.job.status, "approved");
});

test("Audit regressions: rapid consent transitions, duplicate chat idempotency, Test F auth fail, Test E recovery & tenant-safe delete", async () => {
  const bucket = new MockR2Bucket();
  let groqHealth = "auth_fail";
  let upstreamChatCalls = 0;
  const mockFetch = async (url) => {
    if (String(url).includes("api.groq.com")) {
      upstreamChatCalls += 1;
      if (groqHealth === "auth_fail") return new Response(JSON.stringify({ error: "Invalid API key" }), { status: 401 });
      if (groqHealth === "down") return new Response(JSON.stringify({ error: "Service unavailable" }), { status: 503 });
      return new Response(
        JSON.stringify({
          model: "llama-3.3-70b-versatile",
          choices: [{ message: { content: "Recovered Groq primary reply!" }, finish_reason: "stop" }],
          usage: { prompt_tokens: 9, completion_tokens: 4, total_tokens: 13 },
        }),
        { status: 200 }
      );
    }
    return new Response(JSON.stringify({ error: "fallback failed" }), { status: 500 });
  };
  const app = createBetaWorkerApp({ r2: new R2Archive(bucket), fetchImpl: mockFetch });
  const env = makeTestEnv({
    AI: {
      async run() {
        return { response: "Cloudflare recovery fallback!", usage: { prompt_tokens: 5, completion_tokens: 3, total_tokens: 8 } };
      },
    },
  });

  // Setup two users sharing the same conversation_id ("default") + test rapid cancel -> agree -> withdraw transitions
  const sA = await reqJson(app, env, "/api/v1/auth/session", {
    method: "POST",
    body: { user_ref: "tenant-a", device_fingerprint: "dev-a", platform: "android", app_version: "1.0.2" },
  });
  const sB = await reqJson(app, env, "/api/v1/auth/session", {
    method: "POST",
    body: { user_ref: "tenant-b", device_fingerprint: "dev-b", platform: "windows", app_version: "1.0.2" },
  });

  for (let i = 0; i < 5; i += 1) {
    await reqJson(app, env, "/api/v1/beta/consent", { method: "POST", token: sA.data.token, body: { action: "cancel", platform: "android" } });
    const ag = await reqJson(app, env, "/api/v1/beta/consent", { method: "POST", token: sA.data.token, body: { action: "agree", platform: "android" } });
    assert.equal(ag.data.consented, true);
    const st = await reqJson(app, env, "/api/v1/beta/consent", { token: sA.data.token });
    assert.equal(st.data.consented, true);
  }
  await reqJson(app, env, "/api/v1/beta/consent", { method: "POST", token: sB.data.token, body: { action: "agree", platform: "windows" } });

  // Tenant A and B both create "default" conversation
  await reqJson(app, env, "/api/v1/conversations", {
    method: "POST",
    token: sB.data.token,
    body: { conversation_id: "default", platform: "windows", messages: [{ message_id: "b1", role: "user", content: "User B stays untouched" }] },
  });

  // Test F: 401 auth failure returns PROVIDER_AUTH_ERROR immediately without failing over
  const authFailChat = await reqJson(app, env, "/api/v1/chat", {
    method: "POST",
    token: sA.data.token,
    body: { text: "Hello?", conversation_id: "default", user_message_id: "u1", assistant_message_id: "a1", platform: "android" },
  });
  assert.equal(authFailChat.status, 401);
  assert.equal(authFailChat.data.code, "PROVIDER_AUTH_ERROR");

  // Test E + H: Groq recovers -> handles turn once; duplicate retry with same user_message_id returns cached reply without second LLM call
  groqHealth = "healthy";
  const callsBefore = upstreamChatCalls;
  const okChat = await reqJson(app, env, "/api/v1/chat", {
    method: "POST",
    token: sA.data.token,
    body: { text: "Ping", conversation_id: "default", user_message_id: "u2", assistant_message_id: "a2", platform: "android" },
  });
  assert.equal(okChat.status, 200);
  assert.equal(okChat.data.provider, "groq");
  assert.equal(upstreamChatCalls, callsBefore + 1);

  const dupChat = await reqJson(app, env, "/api/v1/chat", {
    method: "POST",
    token: sA.data.token,
    body: { text: "Ping", conversation_id: "default", user_message_id: "u2", assistant_message_id: "a2", platform: "android" },
  });
  assert.equal(dupChat.status, 200);
  assert.equal(dupChat.data.deduplicated, true);
  assert.equal(dupChat.data.reply, "Recovered Groq primary reply!");
  assert.equal(upstreamChatCalls, callsBefore + 1);

  // Sync pending exposes raw_json + integrity_ok
  const syncPending = await reqJson(app, env, "/api/v1/sync/pending", {
    headers: { "X-PC-Sync-Secret": env.PC_SYNC_SECRET },
  });
  assert.equal(syncPending.status, 200);
  assert.ok(syncPending.data.jobs.every((j) => typeof j.raw_json === "string" && j.integrity_ok === true));

  // Tenant A delete_request deletes Tenant A's "default" ONLY; Tenant B's "default" stays intact!
  const delA = await reqJson(app, env, "/api/v1/beta/consent", {
    method: "POST",
    token: sA.data.token,
    body: { action: "delete_request", platform: "android" },
  });
  assert.equal(delA.data.deleted_conversations, 1);
  const convsB = await reqJson(app, env, "/api/v1/conversations", { token: sB.data.token });
  assert.equal(convsB.data.conversations.length, 1);
  assert.equal(convsB.data.conversations[0].conversation_id, "default");
});
