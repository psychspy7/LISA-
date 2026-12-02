/**
 * LISA Beta Centralized Cloudflare Worker Gateway
 *
 * Responsibilities:
 * - Centralized API for Android, Windows, macOS, and Web LISA clients
 * - Explicit Beta Consent verification & zero-bypass enforcement
 * - Multi-Provider AI Router (Groq -> Cloudflare Workers AI -> OpenRouter)
 * - R2 conversation archive & Supabase structured metadata/audit store
 * - Cloudflare Tunnel PC Sync coordination endpoints
 * - Dynamic Admin Panel (/admin + /api/v1/admin/*)
 */
import { ADMIN_HTML } from "./admin_ui.js";
import {
  SlidingWindowLimiter,
  compareSemver,
  constantTimeEqual,
  encryptSecret,
  hashPasswordPbkdf2,
  maskApiKey,
  randomHex,
  sha256Hex,
  signJwt,
  verifyJwt,
  verifyPasswordPbkdf2,
} from "./auth.js";
import { R2Archive } from "./r2.js";
import { detectSensitiveMaterial, redactSensitiveText } from "./redaction.js";
import { MultiProviderRouter, ProviderError } from "./router.js";
import { MemoryStore, SupabaseStore } from "./storage.js";

const DEFAULT_CONSENT_POLICY_VERSION = "2026-11-30.v1";

export const BETA_DATA_POLICY = {
  version: DEFAULT_CONSENT_POLICY_VERSION,
  title: "LISA Beta Program Data Policy",
  summary:
    "LISA Beta collects consented conversations and minimal technical metadata to improve LISA, evaluate model quality, and prepare structured AI training datasets.",
  collected_data: [
    "User messages and LISA responses generated after explicit AGREE & ENTER consent",
    "Conversation IDs, message IDs, timestamps, model identifier, app version, and client platform (android/windows/macos/web)",
    "Optional user feedback flags and internal non-identifying user/device IDs",
  ],
  excluded_data: [
    "Unrelated device files, contacts, raw microphone audio recordings, and unconsented conversations",
    "Secrets/API keys detected by automated redaction rules are scrubbed before training dataset preparation",
  ],
  storage_and_access: [
    "Structured account/consent/device metadata is stored in Supabase with Row Level Security",
    "Conversation archives are stored privately in Cloudflare R2 and synchronized via authenticated Cloudflare Tunnel to the developer's authorized primary PC (LISA-TRAINING/)",
    "Authorized administrators may review collected conversations for debugging, safety, and training preparation",
  ],
  third_party_providers: ["Cloudflare Workers & R2", "Supabase", "Groq", "Cloudflare Workers AI", "OpenRouter"],
  retention_and_rights: {
    default_retention_days: 90,
    reversible_consent: true,
    withdrawal_effect: "Immediately stops future beta collection and PC synchronization for that user",
    deletion_effect:
      "Deletes or scrubs records across Supabase, Cloudflare R2, and queued PC sync datasets; does not claim retroactive removal from already-trained model weights",
  },
};

const VALID_PLATFORMS = new Set(["android", "windows", "macos", "web"]);

function buildCorsHeaders(env, origin = "*") {
  const allow = String(env.CORS_ALLOW_ORIGINS || "*").trim() || "*";
  const respOrigin = allow === "*" ? "*" : allow.split(",").map((s) => s.trim()).includes(origin) ? origin : allow.split(",")[0].trim();
  return {
    "Access-Control-Allow-Origin": respOrigin,
    "Access-Control-Allow-Methods": "GET, POST, PUT, PATCH, DELETE, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type, Authorization, X-LISA-App-Version, X-LISA-Platform, X-PC-Sync-Secret",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
  };
}

function jsonResp(data, status = 200, env = {}, origin = "*", extraHeaders = {}) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      ...buildCorsHeaders(env, origin),
      ...extraHeaders,
    },
  });
}

async function readJsonBody(request) {
  try {
    return await request.json();
  } catch {
    return null;
  }
}

function bearerToken(request) {
  const h = request.headers.get("Authorization") || "";
  const m = h.match(/^Bearer\s+(.+)$/i);
  return m ? m[1].trim() : "";
}

export function createBetaWorkerApp({ store = null, r2 = null, fetchImpl = fetch } = {}) {
  const limiter = new SlidingWindowLimiter();
  let defaultMemoryStore = store;

  function resolveInfra(env) {
    const activeStore =
      store ||
      (env.SUPABASE_URL && env.SUPABASE_SERVICE_ROLE_KEY
        ? new SupabaseStore(env.SUPABASE_URL, env.SUPABASE_SERVICE_ROLE_KEY)
        : (defaultMemoryStore ||= new MemoryStore()));
    const activeR2 = r2 || new R2Archive(env.LISA_R2 || null);
    const router = new MultiProviderRouter(activeStore, { fetchImpl });
    return { store: activeStore, r2: activeR2, router };
  }

  async function getRuntimePolicySettings(activeStore, env) {
    const settings = await activeStore.getAppSettings();
    return {
      min_supported_version: String(settings.min_supported_version || env.MIN_SUPPORTED_APP_VERSION || "1.0.0"),
      consent_policy_version: String(settings.consent_policy_version || env.CURRENT_CONSENT_POLICY_VERSION || DEFAULT_CONSENT_POLICY_VERSION),
      maintenance_mode: Boolean(settings.maintenance_mode),
      rate_limit_rpm: Math.max(10, Number(settings.rate_limit_rpm || 60)),
      retention_days: Math.max(1, Number(settings.retention_days || env.BETA_RETENTION_DAYS || 90)),
      feature_flags: settings.feature_flags || { beta_chat: true, pc_sync: true, user_feedback: true },
    };
  }

  async function requireSession(request, env, activeStore) {
    const tok = bearerToken(request);
    if (!tok) return null;
    const payload = await verifyJwt(tok, env.JWT_SIGNING_SECRET);
    if (!payload) return null;
    if (await activeStore.isTokenRevoked(payload.jti)) return null;
    return payload;
  }

  async function requireConsentedUser(request, env, activeStore, policyVersion) {
    const session = await requireSession(request, env, activeStore);
    if (!session || session.scope !== "beta_user") {
      return { error: jsonResp({ error: "Valid beta user authentication required.", code: "AUTH_REQUIRED" }, 401, env) };
    }
    const user = await activeStore.getUserById(session.sub);
    if (!user || user.account_status !== "active") {
      return { error: jsonResp({ error: "Account is suspended or deleted.", code: "ACCOUNT_INACTIVE" }, 403, env) };
    }
    const latest = await activeStore.getLatestConsent(user.id);
    if (!latest || latest.consent_status !== "agreed") {
      return {
        error: jsonResp(
          {
            error: "Explicit LISA Beta consent is required before accessing beta collection or chat.",
            code: "CONSENT_REQUIRED",
            policy_version: policyVersion,
          },
          403,
          env
        ),
      };
    }
    if (latest.consent_policy_version !== policyVersion) {
      return {
        error: jsonResp(
          {
            error: "Beta data policy has updated; renewed explicit consent is required.",
            code: "CONSENT_RENEWAL_REQUIRED",
            policy_version: policyVersion,
            user_policy_version: latest.consent_policy_version,
          },
          403,
          env
        ),
      };
    }
    return { session, user, consent: latest };
  }

  async function requireAdmin(request, env, activeStore) {
    const session = await requireSession(request, env, activeStore);
    if (!session || session.scope !== "admin") {
      return null;
    }
    return session;
  }

  function verifyPcSync(request, env) {
    const expected = String(env.PC_SYNC_SECRET || "").trim();
    if (!expected) return false;
    const supplied = request.headers.get("X-PC-Sync-Secret") || bearerToken(request);
    return constantTimeEqual(supplied, expected);
  }

  return {
    async fetch(request, env = {}) {
      const origin = request.headers.get("Origin") || "*";
      if (request.method === "OPTIONS") {
        return new Response(null, { status: 204, headers: buildCorsHeaders(env, origin) });
      }

      const url = new URL(request.url);
      const path = url.pathname.replace(/\/+$/, "") || "/";
      const { store: activeStore, r2: activeR2, router } = resolveInfra(env);

      // Admin Web Dashboard UI
      if ((path === "/admin" || path.startsWith("/admin/")) && request.method === "GET") {
        return new Response(ADMIN_HTML, {
          status: 200,
          headers: {
            "Content-Type": "text/html; charset=utf-8",
            "Content-Security-Policy": "default-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:;",
            "X-Frame-Options": "DENY",
            "Cache-Control": "no-store",
          },
        });
      }

      const runtimeCfg = await getRuntimePolicySettings(activeStore, env);

      // Rate Limiting (exempt /api/v1/health)
      if (path !== "/api/v1/health") {
        const ip = request.headers.get("CF-Connecting-IP") || request.headers.get("X-Forwarded-For") || "local";
        const rl = limiter.allow(`${ip}:${path.startsWith("/api/v1/auth") ? "auth" : "api"}`, runtimeCfg.rate_limit_rpm, 60000);
        if (!rl.allowed) {
          return jsonResp(
            { error: "Rate limit exceeded. Please slow down.", code: "RATE_LIMITED", retry_after_sec: rl.retryAfterSec },
            429,
            env,
            origin,
            { "Retry-After": String(rl.retryAfterSec) }
          );
        }
      }

      // Client Version Compatibility Gate for non-admin client endpoints
      const isClientApi =
        path.startsWith("/api/v1/chat") ||
        path.startsWith("/api/v1/conversations") ||
        path.startsWith("/api/v1/beta/") ||
        path === "/api/v1/config" ||
        path === "/api/v1/models";
      if (isClientApi) {
        const clientVer = request.headers.get("X-LISA-App-Version");
        if (clientVer && compareSemver(clientVer, runtimeCfg.min_supported_version) < 0) {
          return jsonResp(
            {
              error: `LISA ${clientVer} is no longer supported. Please update to ${runtimeCfg.min_supported_version} or newer.`,
              code: "UPDATE_REQUIRED",
              min_supported_version: runtimeCfg.min_supported_version,
            },
            426,
            env,
            origin
          );
        }
        if (runtimeCfg.maintenance_mode) {
          return jsonResp(
            { error: "LISA Beta is temporarily in maintenance mode. Please try again shortly.", code: "MAINTENANCE_MODE" },
            503,
            env,
            origin
          );
        }
      }

      // -------------------------------------------------------------------
      // 1. Health & Public Metadata
      // -------------------------------------------------------------------
      if (path === "/api/v1/health" && request.method === "GET") {
        const dbHealth = await activeStore.ping();
        const providers = await activeStore.getProviders();
        const pcHb = runtimeCfg.feature_flags && (await activeStore.getAppSettings()).pc_sync_heartbeat;
        return jsonResp(
          {
            status: dbHealth.ok ? "ok" : "degraded",
            service: "lisa-beta-gateway",
            version: String(env.APP_VERSION || "1.0.2"),
            min_supported_version: runtimeCfg.min_supported_version,
            consent_policy_version: runtimeCfg.consent_policy_version,
            maintenance_mode: runtimeCfg.maintenance_mode,
            supabase: dbHealth.ok ? "connected" : dbHealth.error,
            storage_mode: env.SUPABASE_URL && env.SUPABASE_SERVICE_ROLE_KEY ? "supabase" : "memory_ephemeral",
            r2: activeR2.available ? "connected" : "unconfigured",
            pc_sync: pcHb || { status: "awaiting_heartbeat" },
            providers: providers.map((p) => ({
              name: p.provider_name,
              priority: p.priority,
              enabled: p.enabled,
              maintenance_disabled: p.maintenance_disabled,
              health_status: p.health_status,
            })),
          },
          200,
          env,
          origin
        );
      }

      if (path === "/api/v1/beta/policy" && request.method === "GET") {
        return jsonResp(
          { ...BETA_DATA_POLICY, version: runtimeCfg.consent_policy_version, retention_days: runtimeCfg.retention_days },
          200,
          env,
          origin
        );
      }

      if (path === "/api/v1/config" && request.method === "GET") {
        const models = await activeStore.listModelConfigs();
        const activeModel = models.find((m) => m.is_active) || models[0] || null;
        return jsonResp(
          {
            app_version: String(env.APP_VERSION || "1.0.2"),
            min_supported_version: runtimeCfg.min_supported_version,
            consent_policy_version: runtimeCfg.consent_policy_version,
            maintenance_mode: runtimeCfg.maintenance_mode,
            feature_flags: runtimeCfg.feature_flags,
            active_model: activeModel
              ? { model_name: activeModel.model_name, provider: activeModel.provider, version: activeModel.version }
              : null,
          },
          200,
          env,
          origin
        );
      }

      if (path === "/api/v1/models" && request.method === "GET") {
        const providers = await activeStore.getProviders();
        return jsonResp(
          {
            version: String(env.APP_VERSION || "1.0.2"),
            routing_priority: providers
              .filter((p) => p.enabled && !p.maintenance_disabled)
              .sort((a, b) => a.priority - b.priority)
              .map((p) => ({ provider: p.provider_name, model: p.model_id, priority: p.priority, health: p.health_status })),
          },
          200,
          env,
          origin
        );
      }

      // -------------------------------------------------------------------
      // 2. Authentication (Beta Client Sessions & Admin PBKDF2 Auth)
      // -------------------------------------------------------------------
      if (path === "/api/v1/auth/session" && request.method === "POST") {
        const body = await readJsonBody(request);
        if (!body || !body.user_ref || !body.device_fingerprint || !body.platform) {
          return jsonResp({ error: "user_ref, device_fingerprint, and platform are required." }, 422, env, origin);
        }
        const platform = String(body.platform).toLowerCase();
        if (!VALID_PLATFORMS.has(platform)) {
          return jsonResp({ error: "Unsupported platform." }, 422, env, origin);
        }
        const user = await activeStore.upsertUser({
          external_user_ref: String(body.user_ref).slice(0, 128),
          display_name: String(body.display_name || "Beta Tester").slice(0, 80),
          email: body.email ? String(body.email).slice(0, 160) : null,
        });
        if (user.account_status !== "active") {
          return jsonResp({ error: "Account is suspended or deleted." }, 403, env, origin);
        }
        const device = await activeStore.upsertDevice({
          user_id: user.id,
          device_fingerprint: String(body.device_fingerprint).slice(0, 128),
          platform,
          app_version: String(body.app_version || "1.0.2").slice(0, 32),
        });
        const latestConsent = await activeStore.getLatestConsent(user.id);
        const consented =
          Boolean(latestConsent) &&
          latestConsent.consent_status === "agreed" &&
          latestConsent.consent_policy_version === runtimeCfg.consent_policy_version;
        const issued = await signJwt(
          { sub: user.id, scope: "beta_user", platform, device_id: device.id },
          env.JWT_SIGNING_SECRET,
          86400 * 7
        );
        return jsonResp(
          {
            token: issued.token,
            expires_at: issued.expiresAt,
            user_id: user.id,
            device_id: device.id,
            consented,
            consent_status: latestConsent?.consent_status || "pending",
            policy_version: runtimeCfg.consent_policy_version,
          },
          200,
          env,
          origin
        );
      }

      if (path === "/api/v1/auth/logout" && request.method === "POST") {
        const session = await requireSession(request, env, activeStore);
        if (!session) return jsonResp({ error: "Authentication required." }, 401, env, origin);
        await activeStore.revokeToken(session.jti, new Date(session.exp * 1000).toISOString());
        return jsonResp({ ok: true }, 200, env, origin);
      }

      if (path === "/api/v1/auth/admin/setup" && request.method === "POST") {
        const setupSecret = String(env.ADMIN_SETUP_SECRET || "").trim();
        if (!setupSecret) {
          return jsonResp({ error: "ADMIN_SETUP_SECRET is not configured on Worker." }, 503, env, origin);
        }
        const body = await readJsonBody(request);
        if (!body || !constantTimeEqual(body.setup_secret, setupSecret)) {
          return jsonResp({ error: "Invalid setup secret." }, 403, env, origin);
        }
        const count = await activeStore.countAdmins();
        if (count > 0) {
          return jsonResp({ error: "Initial admin account already exists." }, 409, env, origin);
        }
        const username = String(body.username || "").trim();
        if (username.length < 3) return jsonResp({ error: "Username must be at least 3 chars." }, 422, env, origin);
        const hashed = await hashPasswordPbkdf2(body.password);
        const admin = await activeStore.createAdmin({
          username,
          password_hash: hashed.hash,
          password_salt: hashed.salt,
          role: "superadmin",
        });
        await activeStore.appendAuditLog({ admin_id: admin.username, action: "admin.setup", target: admin.id });
        return jsonResp({ ok: true, id: admin.id, username: admin.username }, 201, env, origin);
      }

      if (path === "/api/v1/auth/admin/login" && request.method === "POST") {
        const body = await readJsonBody(request);
        if (!body || !body.username || !body.password) {
          return jsonResp({ error: "username and password are required." }, 422, env, origin);
        }
        const admin = await activeStore.getAdminByUsername(String(body.username).trim());
        if (!admin || !admin.is_active) {
          return jsonResp({ error: "Invalid administrator credentials." }, 401, env, origin);
        }
        const ok = await verifyPasswordPbkdf2(body.password, admin.password_salt, admin.password_hash);
        if (!ok) {
          return jsonResp({ error: "Invalid administrator credentials." }, 401, env, origin);
        }
        await activeStore.touchAdminLogin(admin.id);
        const issued = await signJwt({ sub: admin.id, username: admin.username, role: admin.role, scope: "admin" }, env.JWT_SIGNING_SECRET, 43200);
        await activeStore.appendAuditLog({ admin_id: admin.username, action: "admin.login", target: admin.id });
        return jsonResp(
          { token: issued.token, expires_at: issued.expiresAt, admin: { id: admin.id, username: admin.username, role: admin.role } },
          200,
          env,
          origin
        );
      }

      if (path === "/api/v1/auth/admin/me" && request.method === "GET") {
        const admin = await requireAdmin(request, env, activeStore);
        if (!admin) return jsonResp({ error: "Admin authentication required." }, 401, env, origin);
        return jsonResp({ id: admin.sub, username: admin.username, role: admin.role }, 200, env, origin);
      }

      // -------------------------------------------------------------------
      // 3. Beta Consent Enrollment, Withdrawal & Deletion Workflow
      // -------------------------------------------------------------------
      if (path === "/api/v1/beta/consent" && request.method === "GET") {
        const session = await requireSession(request, env, activeStore);
        if (!session || session.scope !== "beta_user") {
          return jsonResp({ error: "Authentication required." }, 401, env, origin);
        }
        const user = await activeStore.getUserById(session.sub);
        if (!user || user.account_status !== "active") {
          return jsonResp({ error: "Account is suspended or deleted.", code: "ACCOUNT_INACTIVE" }, 403, env, origin);
        }
        const latest = await activeStore.getLatestConsent(session.sub);
        const agreed = Boolean(latest && latest.consent_status === "agreed" && latest.consent_policy_version === runtimeCfg.consent_policy_version);
        return jsonResp(
          {
            consented: agreed,
            consent_status: latest?.consent_status || "pending",
            user_policy_version: latest?.consent_policy_version || null,
            required_policy_version: runtimeCfg.consent_policy_version,
            consent_timestamp: latest?.consent_timestamp || null,
            withdrawal_timestamp: latest?.withdrawal_timestamp || null,
          },
          200,
          env,
          origin
        );
      }

      if (path === "/api/v1/beta/consent" && request.method === "POST") {
        const session = await requireSession(request, env, activeStore);
        if (!session || session.scope !== "beta_user") {
          return jsonResp({ error: "Authentication required." }, 401, env, origin);
        }
        const user = await activeStore.getUserById(session.sub);
        if (!user || user.account_status !== "active") {
          return jsonResp({ error: "Account is suspended or deleted.", code: "ACCOUNT_INACTIVE" }, 403, env, origin);
        }
        const body = await readJsonBody(request);
        const action = String(body?.action || "").toLowerCase();
        const platform = String(body?.platform || session.platform || "web").toLowerCase();
        if (!VALID_PLATFORMS.has(platform)) return jsonResp({ error: "Invalid platform." }, 422, env, origin);

        if (action === "agree") {
          const rec = await activeStore.recordConsent({
            user_id: session.sub,
            consent_status: "agreed",
            consent_policy_version: runtimeCfg.consent_policy_version,
            client_platform: platform,
            device_id: session.device_id || null,
            event_note: "Explicit AGREE & ENTER enrollment",
          });
          return jsonResp({ ok: true, consented: true, consent: rec }, 200, env, origin);
        }

        if (action === "cancel") {
          const rec = await activeStore.recordConsent({
            user_id: session.sub,
            consent_status: "pending",
            consent_policy_version: runtimeCfg.consent_policy_version,
            client_platform: platform,
            device_id: session.device_id || null,
            event_note: "User cancelled beta consent screen",
          });
          return jsonResp({ ok: true, consented: false, consent: rec }, 200, env, origin);
        }

        if (action === "withdraw") {
          const rec = await activeStore.recordConsent({
            user_id: session.sub,
            consent_status: "withdrawn",
            consent_policy_version: runtimeCfg.consent_policy_version,
            client_platform: platform,
            device_id: session.device_id || null,
            event_note: "User withdrew beta consent",
          });
          return jsonResp({ ok: true, consented: false, consent: rec }, 200, env, origin);
        }

        if (action === "delete_request") {
          await activeStore.recordConsent({
            user_id: session.sub,
            consent_status: "deleted",
            consent_policy_version: runtimeCfg.consent_policy_version,
            client_platform: platform,
            device_id: session.device_id || null,
            event_note: "User requested full data deletion",
          });
          const userConvs = await activeStore.listConversations({ userId: session.sub });
          for (const c of userConvs) {
            if (activeR2.available && c.r2_key) await activeR2.deleteKey(c.r2_key);
            await activeStore.updateConversationFlags(
              c.conversation_id,
              {
                deleted_at: new Date().toISOString(),
                excluded_from_training: true,
              },
              session.sub
            );
          }
          await activeStore.createSyncJob({
            job_type: "delete_propagate",
            user_id: session.sub,
            conversation_id: "*",
            r2_key: `lisa-beta/conversations/*/${session.sub}/`,
          });
          const delReq = await activeStore.createDeletionRequest({
            user_id: session.sub,
            scope: "all",
            status: "processing",
          });
          await activeStore.appendAuditLog({
            admin_id: "user:" + session.sub.slice(0, 8),
            action: "beta.delete_request",
            target: session.sub,
            details: { deleted_conversations: userConvs.length },
          });
          return jsonResp({ ok: true, deletion_request: delReq, deleted_conversations: userConvs.length }, 200, env, origin);
        }

        return jsonResp({ error: "Invalid consent action (agree|cancel|withdraw|delete_request)." }, 422, env, origin);
      }

      // -------------------------------------------------------------------
      // 4. Consented Conversation Ingestion & Retrieval (R2 + Deduplication)
      // -------------------------------------------------------------------
      if (path === "/api/v1/conversations" && request.method === "POST") {
        const authRes = await requireConsentedUser(request, env, activeStore, runtimeCfg.consent_policy_version);
        if (authRes.error) return authRes.error;
        const { user } = authRes;

        const body = await readJsonBody(request);
        if (!body || !body.conversation_id || !Array.isArray(body.messages) || body.messages.length === 0) {
          return jsonResp({ error: "conversation_id and non-empty messages[] are required." }, 422, env, origin);
        }
        const platform = String(body.platform || "web").toLowerCase();
        if (!VALID_PLATFORMS.has(platform)) return jsonResp({ error: "Invalid platform." }, 422, env, origin);

        // Deduplicate messages by message_id + redact secrets
        const existingIdx = await activeStore.getConversationIndex(String(body.conversation_id), user.id);
        let mergedMessages = [];
        if (existingIdx && activeR2.available) {
          const prevObj = await activeR2.getObjectJson(existingIdx.r2_key).catch(() => null);
          if (prevObj?.data?.messages) mergedMessages = prevObj.data.messages;
        }
        const seenIds = new Set(mergedMessages.map((m) => m.message_id));
        let added = 0;
        for (const rawMsg of body.messages) {
          const msgId = String(rawMsg.message_id || "").trim();
          if (!msgId || seenIds.has(msgId)) continue;
          seenIds.add(msgId);
          const { text: cleanContent, redactedRules } = redactSensitiveText(rawMsg.content || "", { redactSecrets: true });
          mergedMessages.push({
            message_id: msgId,
            role: rawMsg.role === "assistant" ? "assistant" : "user",
            content: cleanContent,
            timestamp: rawMsg.timestamp || new Date().toISOString(),
            feedback: rawMsg.feedback || null,
            redacted_rules: redactedRules,
          });
          added += 1;
        }

        if (added === 0 && existingIdx) {
          return jsonResp({ ok: true, deduplicated: true, conversation_id: body.conversation_id, message_count: existingIdx.message_count }, 200, env, origin);
        }

        mergedMessages.sort((a, b) => String(a.timestamp).localeCompare(String(b.timestamp)));
        const record = {
          schema_version: "1.0.2",
          conversation_id: String(body.conversation_id),
          user_id: user.id,
          platform,
          app_version: String(body.app_version || "1.0.2"),
          model: String(body.model || "unknown"),
          provider: String(body.provider || "unknown"),
          consented: true,
          consent_policy_version: runtimeCfg.consent_policy_version,
          metadata: body.metadata && typeof body.metadata === "object" ? body.metadata : {},
          created_at: existingIdx?.created_at || mergedMessages[0]?.timestamp || new Date().toISOString(),
          updated_at: new Date().toISOString(),
          messages: mergedMessages,
        };

        const stored = await activeR2.putConversation(user.id, record.conversation_id, record);
        const idxRow = await activeStore.upsertConversationIndex({
          user_id: user.id,
          conversation_id: record.conversation_id,
          r2_key: stored.key,
          content_sha256: stored.sha256,
          platform,
          model: record.model,
          provider: record.provider,
          app_version: record.app_version,
          message_count: mergedMessages.length,
          byte_size: stored.byteSize,
        });
        const syncJob = await activeStore.createSyncJob({
          job_type: "ingest_sync",
          user_id: user.id,
          conversation_id: record.conversation_id,
          r2_key: stored.key,
          content_sha256: stored.sha256,
        });

        return jsonResp(
          {
            ok: true,
            conversation_id: record.conversation_id,
            added_messages: added,
            message_count: mergedMessages.length,
            r2_key: stored.key,
            sha256: stored.sha256,
            sync_job_id: syncJob?.id || null,
            index_id: idxRow?.id || null,
          },
          200,
          env,
          origin
        );
      }

      if (path === "/api/v1/conversations" && request.method === "GET") {
        const authRes = await requireConsentedUser(request, env, activeStore, runtimeCfg.consent_policy_version);
        if (authRes.error) return authRes.error;
        const rows = await activeStore.listConversations({ userId: authRes.user.id });
        return jsonResp({ conversations: rows }, 200, env, origin);
      }

      // -------------------------------------------------------------------
      // 5. Centralized Multi-Provider AI Chat Gateway (/api/v1/chat)
      // -------------------------------------------------------------------
      if ((path === "/api/v1/chat" || path === "/api/v1/chat/stream") && request.method === "POST") {
        const authRes = await requireConsentedUser(request, env, activeStore, runtimeCfg.consent_policy_version);
        if (authRes.error) return authRes.error;
        const { user } = authRes;

        const body = await readJsonBody(request);
        const messages = Array.isArray(body?.messages) ? body.messages : [];
        const userText = String(body?.text || body?.message || "").trim();
        if (!messages.length && !userText) {
          return jsonResp({ error: "messages[] or text is required." }, 422, env, origin);
        }

        const modelCfgs = await activeStore.listModelConfigs();
        const activeCfg = modelCfgs.find((m) => m.is_active) || modelCfgs[0];
        const sysPrompt = String(activeCfg?.configuration?.system_prompt || "You are LISA, KITTY CORP's warm, witty AI companion.");
        const fullMessages = [{ role: "system", content: sysPrompt }, ...messages];
        if (userText && (!messages.length || messages[messages.length - 1]?.content !== userText)) {
          fullMessages.push({ role: "user", content: userText });
        }

        const convId = body?.conversation_id ? String(body.conversation_id) : "";
        const reqUserMsgId = body?.user_message_id ? String(body.user_message_id).trim() : "";
        const reqAsstMsgId = body?.assistant_message_id ? String(body.assistant_message_id).trim() : "";
        let existingIdx = null;
        let prevMsgs = [];
        if (convId && activeR2.available) {
          existingIdx = await activeStore.getConversationIndex(convId, user.id);
          if (existingIdx) {
            const prevObj = await activeR2.getObjectJson(existingIdx.r2_key).catch(() => null);
            if (prevObj?.data?.messages) prevMsgs = prevObj.data.messages;
          }
          // Duplicate request protection (Test H): return cached assistant reply cleanly
          if (reqUserMsgId) {
            const uIdx = prevMsgs.findIndex((m) => m.message_id === reqUserMsgId);
            if (uIdx !== -1) {
              const cachedAsst =
                (reqAsstMsgId && prevMsgs.find((m) => m.message_id === reqAsstMsgId)) ||
                prevMsgs.slice(uIdx + 1).find((m) => m.role === "assistant");
              if (cachedAsst) {
                if (path === "/api/v1/chat/stream") {
                  const sse =
                    `event: delta\ndata: ${JSON.stringify({ text: cachedAsst.content, provider: existingIdx?.provider || "cached", model: existingIdx?.model || "cached" })}\n\n` +
                    `event: done\ndata: ${JSON.stringify({ finish_reason: "stop", deduplicated: true, provider: existingIdx?.provider || "cached", model: existingIdx?.model || "cached" })}\n\n`;
                  return new Response(sse, {
                    status: 200,
                    headers: { "Content-Type": "text/event-stream; charset=utf-8", "Cache-Control": "no-store", ...buildCorsHeaders(env, origin) },
                  });
                }
                return jsonResp(
                  {
                    reply: cachedAsst.content,
                    provider: existingIdx?.provider || "cached",
                    model: existingIdx?.model || "cached",
                    finish_reason: "stop",
                    usage: { prompt_tokens: 0, completion_tokens: 0, total_tokens: 0 },
                    latency_ms: 0,
                    failover_used: false,
                    deduplicated: true,
                  },
                  200,
                  env,
                  origin
                );
              }
            }
          }
        }

        try {
          const result = await router.routeChat({
            messages: fullMessages,
            temperature: body?.temperature ?? activeCfg?.configuration?.temperature,
            maxTokens: body?.max_tokens ?? activeCfg?.configuration?.max_tokens,
            env,
          });

          // Automatically archive turn in R2 if conversation_id + message IDs supplied
          if (convId && activeR2.available) {
            const uMsgId = reqUserMsgId || `u-${randomHex(8)}`;
            const aMsgId = reqAsstMsgId || `a-${randomHex(8)}`;
            const platform = VALID_PLATFORMS.has(String(body.platform || "").toLowerCase())
              ? String(body.platform).toLowerCase()
              : "web";

            const seen = new Set(prevMsgs.map((m) => m.message_id));
            let mutated = false;
            if (userText && !seen.has(uMsgId)) {
              prevMsgs.push({
                message_id: uMsgId,
                role: "user",
                content: redactSensitiveText(userText).text,
                timestamp: new Date().toISOString(),
              });
              mutated = true;
            }
            if (!seen.has(aMsgId)) {
              prevMsgs.push({
                message_id: aMsgId,
                role: "assistant",
                content: redactSensitiveText(result.text, { redactSecrets: true }).text,
                timestamp: new Date().toISOString(),
              });
              mutated = true;
            }
            if (mutated) {
              const rec = {
                schema_version: "1.0.2",
                conversation_id: convId,
                user_id: user.id,
                platform,
                app_version: String(body.app_version || "1.0.2"),
                model: result.model,
                provider: result.provider,
                consented: true,
                consent_policy_version: runtimeCfg.consent_policy_version,
                created_at: existingIdx?.created_at || new Date().toISOString(),
                updated_at: new Date().toISOString(),
                messages: prevMsgs,
              };
              const stored = await activeR2.putConversation(user.id, convId, rec);
              await activeStore.upsertConversationIndex({
                user_id: user.id,
                conversation_id: convId,
                r2_key: stored.key,
                content_sha256: stored.sha256,
                platform,
                model: result.model,
                provider: result.provider,
                app_version: rec.app_version,
                message_count: prevMsgs.length,
                byte_size: stored.byteSize,
              });
              await activeStore.createSyncJob({
                job_type: "ingest_sync",
                user_id: user.id,
                conversation_id: convId,
                r2_key: stored.key,
                content_sha256: stored.sha256,
              });
            }
          }

          if (path === "/api/v1/chat/stream") {
            const sse =
              `event: delta\ndata: ${JSON.stringify({ text: result.text, provider: result.provider, model: result.model })}\n\n` +
              `event: done\ndata: ${JSON.stringify({ finish_reason: result.finishReason, usage: result.usage, provider: result.provider, model: result.model })}\n\n`;
            return new Response(sse, {
              status: 200,
              headers: { "Content-Type": "text/event-stream; charset=utf-8", "Cache-Control": "no-store", ...buildCorsHeaders(env, origin) },
            });
          }

          return jsonResp(
            {
              reply: result.text,
              provider: result.provider,
              model: result.model,
              finish_reason: result.finishReason,
              usage: result.usage,
              latency_ms: result.latencyMs,
              failover_used: result.failoverUsed,
            },
            200,
            env,
            origin
          );
        } catch (err) {
          const status = err instanceof ProviderError ? err.statusCode : 502;
          return jsonResp({ error: err.message, code: err.code || "AI_GATEWAY_ERROR" }, status, env, origin);
        }
      }

      // -------------------------------------------------------------------
      // 6. Cloudflare Tunnel / Primary PC Sync Endpoints (/api/v1/sync/*)
      // -------------------------------------------------------------------
      if (path.startsWith("/api/v1/sync/")) {
        if (!verifyPcSync(request, env)) {
          return jsonResp({ error: "Unauthorized PC sync request." }, 401, env, origin);
        }

        if (path === "/api/v1/sync/pending" && request.method === "GET") {
          const jobs = await activeStore.listSyncJobs({ status: "pending", limit: 100 });
          const enriched = [];
          for (const j of jobs) {
            let record = null;
            let rawJson = null;
            let integrityOk = true;
            if (j.job_type === "ingest_sync" && j.r2_key && activeR2.available) {
              const obj = await activeR2.getObjectJson(j.r2_key).catch(() => null);
              if (obj) {
                record = obj.data;
                rawJson = obj.rawText;
                integrityOk = obj.integrityOk;
              }
            }
            enriched.push({ ...j, record, raw_json: rawJson, integrity_ok: integrityOk });
          }
          return jsonResp({ jobs: enriched }, 200, env, origin);
        }

        if (path === "/api/v1/sync/ack" && request.method === "POST") {
          const body = await readJsonBody(request);
          if (!body || !body.job_id) return jsonResp({ error: "job_id is required." }, 422, env, origin);
          const updated = await activeStore.ackSyncJob(body.job_id, {
            status: body.status === "failed" ? "failed" : "completed",
            error_message: body.error_message || null,
          });
          if (updated?.job_type === "delete_propagate" && updated.status === "completed") {
            const reqs = await activeStore.listDeletionRequests(50);
            for (const r of reqs) {
              if (r.user_id === updated.user_id && r.status !== "completed") {
                await activeStore.updateDeletionRequest(r.id, { status: "completed", completed_at: new Date().toISOString() });
              }
            }
          }
          return jsonResp({ ok: true, job: updated }, 200, env, origin);
        }

        if (path === "/api/v1/sync/heartbeat" && request.method === "POST") {
          const body = await readJsonBody(request);
          const hb = {
            status: "online",
            last_sync_at: body?.last_sync_at || new Date().toISOString(),
            total_local_conversations: Number(body?.total_local_conversations || 0),
            dataset_bytes: Number(body?.dataset_bytes || 0),
            hostname: String(body?.hostname || "primary-pc"),
            updated_at: new Date().toISOString(),
          };
          await activeStore.setAppSetting("pc_sync_heartbeat", hb, "pc-sync-agent");
          return jsonResp({ ok: true, heartbeat: hb }, 200, env, origin);
        }
      }

      // -------------------------------------------------------------------
      // 7. Admin Panel API (/api/v1/admin/*)
      // -------------------------------------------------------------------
      if (path.startsWith("/api/v1/admin/")) {
        const admin = await requireAdmin(request, env, activeStore);
        if (!admin) return jsonResp({ error: "Administrator authentication required." }, 401, env, origin);

        if (path === "/api/v1/admin/overview" && request.method === "GET") {
          const [users, convs, jobs, tJobs, settings, r2Stats, logs, providers] = await Promise.all([
            activeStore.listUsers(),
            activeStore.listConversations(),
            activeStore.listSyncJobs({}),
            activeStore.listTrainingJobs(20),
            activeStore.getAppSettings(),
            activeR2.getStorageStats(),
            activeStore.listAuditLogs(12),
            activeStore.getProviders(),
          ]);
          const platforms = { android: 0, windows: 0, macos: 0, web: 0 };
          let totalDevices = 0;
          for (const u of users) {
            for (const d of u.devices || []) {
              totalDevices += 1;
              if (platforms[d.platform] !== undefined) platforms[d.platform] += 1;
            }
          }
          const totalMessages = convs.reduce((acc, c) => acc + Number(c.message_count || 0), 0);
          const pendingSync = jobs.filter((j) => j.status === "pending").length;
          const hb = settings.pc_sync_heartbeat || null;
          return jsonResp(
            {
              total_users: users.length,
              active_users: users.filter((u) => u.account_status === "active").length,
              total_devices: totalDevices,
              platforms,
              total_conversations: convs.length,
              total_messages: totalMessages,
              r2_object_count: r2Stats.objectCount,
              r2_total_bytes: r2Stats.totalBytes,
              pc_sync_status: hb ? hb.status : "awaiting_heartbeat",
              pc_sync_last_at: hb?.last_sync_at || null,
              pending_sync_jobs: pendingSync,
              eligible_training_records: convs.filter((c) => !c.excluded_from_training && !c.deleted_at).length,
              training_jobs_count: tJobs.length,
              services: {
                worker: "healthy",
                r2: r2Stats.available ? "healthy" : "unconfigured",
                supabase: activeStore.available ? "healthy" : "memory",
                ai_primary: providers[0]?.health_status || "unknown",
              },
              recent_activity: logs,
            },
            200,
            env,
            origin
          );
        }

        if (path === "/api/v1/admin/users" && request.method === "GET") {
          const users = await activeStore.listUsers({
            platform: url.searchParams.get("platform") || "",
            search: url.searchParams.get("search") || "",
            status: url.searchParams.get("status") || "",
          });
          const deletion_requests = await activeStore.listDeletionRequests(100);
          return jsonResp({ users, deletion_requests }, 200, env, origin);
        }

        if (path.startsWith("/api/v1/admin/users/") && request.method === "PATCH") {
          const userId = decodeURIComponent(path.split("/").pop() || "");
          const body = await readJsonBody(request);
          if (!["active", "suspended", "deleted"].includes(body?.account_status)) {
            return jsonResp({ error: "Invalid account_status." }, 422, env, origin);
          }
          const updated = await activeStore.updateUserStatus(userId, body.account_status);
          if (!updated) return jsonResp({ error: "User not found." }, 404, env, origin);
          await activeStore.appendAuditLog({ admin_id: admin.username, action: "user.status_update", target: userId, details: { status: body.account_status } });
          return jsonResp({ ok: true, user: updated }, 200, env, origin);
        }

        if (path === "/api/v1/admin/conversations" && request.method === "GET") {
          const conversations = await activeStore.listConversations({
            userId: url.searchParams.get("user_id") || "",
            platform: url.searchParams.get("platform") || "",
            datePrefix: url.searchParams.get("date") || "",
            search: url.searchParams.get("search") || "",
          });
          return jsonResp({ conversations }, 200, env, origin);
        }

        if (path.startsWith("/api/v1/admin/conversations/")) {
          const convId = decodeURIComponent(path.split("/").pop() || "");
          const targetUserId = url.searchParams.get("user_id") || null;
          if (request.method === "GET") {
            const index = await activeStore.getConversationIndex(convId, targetUserId);
            if (!index) return jsonResp({ error: "Conversation not found." }, 404, env, origin);
            const obj = activeR2.available ? await activeR2.getObjectJson(index.r2_key) : null;
            return jsonResp({ index, record: obj?.data || null, integrity_ok: obj?.integrityOk ?? true }, 200, env, origin);
          }
          if (request.method === "PATCH") {
            const body = await readJsonBody(request);
            const patch = {};
            if (typeof body?.excluded_from_training === "boolean") patch.excluded_from_training = body.excluded_from_training;
            if (["pending", "reviewed", "flagged"].includes(body?.review_status)) patch.review_status = body.review_status;
            const updated = await activeStore.updateConversationFlags(convId, patch, targetUserId || body?.user_id || null);
            if (!updated) return jsonResp({ error: "Conversation not found." }, 404, env, origin);
            await activeStore.appendAuditLog({ admin_id: admin.username, action: "conversation.update", target: convId, details: patch });
            return jsonResp({ ok: true, conversation: updated }, 200, env, origin);
          }
          if (request.method === "DELETE") {
            const index = await activeStore.getConversationIndex(convId, targetUserId);
            if (!index) return jsonResp({ error: "Conversation not found." }, 404, env, origin);
            if (activeR2.available && index.r2_key) await activeR2.deleteKey(index.r2_key);
            await activeStore.updateConversationFlags(convId, { deleted_at: new Date().toISOString(), excluded_from_training: true }, index.user_id);
            await activeStore.createSyncJob({
              job_type: "delete_propagate",
              user_id: index.user_id,
              conversation_id: convId,
              r2_key: index.r2_key,
            });
            await activeStore.appendAuditLog({ admin_id: admin.username, action: "conversation.delete", target: convId });
            return jsonResp({ ok: true }, 200, env, origin);
          }
        }

        if (path === "/api/v1/admin/providers" && request.method === "GET") {
          const providers = (await activeStore.getProviders()).map((p) => {
            const { encrypted_api_key: _drop, ...safe } = p;
            return { ...safe, has_vault_key: Boolean(p.encrypted_api_key) };
          });
          const failover_events = await activeStore.listFailoverEvents(30);
          return jsonResp({ providers, failover_events }, 200, env, origin);
        }

        if (path.startsWith("/api/v1/admin/providers/")) {
          const parts = path.split("/");
          if (parts[parts.length - 1] === "test" && request.method === "POST") {
            const pname = decodeURIComponent(parts[parts.length - 2] || "");
            const testRes = await router.testConnection(pname, env);
            await activeStore.appendAuditLog({ admin_id: admin.username, action: "provider.test", target: pname, details: { ok: testRes.ok } });
            return jsonResp(testRes, 200, env, origin);
          }
          if (request.method === "PUT") {
            const pname = decodeURIComponent(parts[parts.length - 1] || "");
            const body = await readJsonBody(request);
            if (!body) return jsonResp({ error: "Invalid JSON." }, 422, env, origin);
            const patch = {};
            if (typeof body.enabled === "boolean") patch.enabled = body.enabled;
            if (typeof body.maintenance_disabled === "boolean") {
              patch.maintenance_disabled = body.maintenance_disabled;
              patch.health_status = body.maintenance_disabled ? "maintenance" : "healthy";
            }
            if (Number.isFinite(Number(body.priority))) patch.priority = Math.max(1, Math.min(100, Number(body.priority)));
            if (typeof body.model_id === "string" && body.model_id.trim()) patch.model_id = body.model_id.trim();
            if (Number.isFinite(Number(body.timeout_ms))) patch.timeout_ms = Math.max(1000, Math.min(60000, Number(body.timeout_ms)));
            if (Number.isFinite(Number(body.max_retries))) patch.max_retries = Math.max(0, Math.min(5, Number(body.max_retries)));
            if (body.extra_params && typeof body.extra_params === "object") patch.extra_params = body.extra_params;
            if (typeof body.api_key === "string" && body.api_key.trim()) {
              patch.encrypted_api_key = await encryptSecret(body.api_key.trim(), env.VAULT_MASTER_KEY);
              patch.key_mask = maskApiKey(body.api_key.trim());
            }
            const updated = await activeStore.updateProvider(pname, patch);
            if (!updated) return jsonResp({ error: "Provider not found." }, 404, env, origin);
            await activeStore.appendAuditLog({ admin_id: admin.username, action: "provider.update", target: pname, details: { ...patch, encrypted_api_key: patch.encrypted_api_key ? "[REDACTED]" : undefined } });
            const { encrypted_api_key: _drop, ...safe } = updated;
            return jsonResp({ ok: true, provider: safe }, 200, env, origin);
          }
        }

        if (path === "/api/v1/admin/settings") {
          if (request.method === "GET") {
            return jsonResp({ settings: runtimeCfg }, 200, env, origin);
          }
          if (request.method === "PUT") {
            const body = await readJsonBody(request);
            if (!body) return jsonResp({ error: "Invalid JSON." }, 422, env, origin);
            for (const k of ["min_supported_version", "consent_policy_version", "maintenance_mode", "rate_limit_rpm", "retention_days", "feature_flags"]) {
              if (body[k] !== undefined) await activeStore.setAppSetting(k, body[k], admin.username);
            }
            await activeStore.appendAuditLog({ admin_id: admin.username, action: "settings.update", target: "app_settings", details: body });
            return jsonResp({ ok: true, settings: await getRuntimePolicySettings(activeStore, env) }, 200, env, origin);
          }
        }

        if (path === "/api/v1/admin/models") {
          if (request.method === "GET") {
            return jsonResp({ models: await activeStore.listModelConfigs() }, 200, env, origin);
          }
          if (request.method === "POST") {
            const body = await readJsonBody(request);
            if (!body?.model_name || !body?.provider) return jsonResp({ error: "model_name and provider required." }, 422, env, origin);
            const saved = await activeStore.saveModelConfig({
              model_name: String(body.model_name).trim(),
              provider: String(body.provider).trim(),
              configuration: body.configuration || {},
              created_by: admin.username,
            });
            await activeStore.appendAuditLog({ admin_id: admin.username, action: "model.save", target: `v${saved.version}` });
            return jsonResp({ ok: true, model: saved }, 200, env, origin);
          }
        }

        if (path === "/api/v1/admin/models/rollback" && request.method === "POST") {
          const body = await readJsonBody(request);
          const activated = await activeStore.rollbackModelConfig(body?.version);
          if (!activated) return jsonResp({ error: "Model version not found." }, 404, env, origin);
          await activeStore.appendAuditLog({ admin_id: admin.username, action: "model.rollback", target: `v${activated.version}` });
          return jsonResp({ ok: true, model: activated }, 200, env, origin);
        }

        if (path === "/api/v1/admin/training") {
          if (request.method === "GET") {
            const convs = await activeStore.listConversations();
            const syncJobs = await activeStore.listSyncJobs({});
            const jobs = await activeStore.listTrainingJobs(50);
            const eligible = convs.filter((c) => !c.excluded_from_training && !c.deleted_at);
            return jsonResp(
              {
                total_conversations: convs.length,
                eligible_records: eligible.length,
                pending_sync_jobs: syncJobs.filter((j) => j.status === "pending").length,
                dataset_versions: jobs.filter((j) => j.dataset_version).map((j) => j.dataset_version),
                jobs,
              },
              200,
              env,
              origin
            );
          }
          if (request.method === "POST") {
            const body = await readJsonBody(request);
            const action = String(body?.action || "");
            const convs = (await activeStore.listConversations()).filter((c) => !c.excluded_from_training && !c.deleted_at);
            if (action === "prepare_dataset") {
              const ver = `dataset-v${Date.now()}`;
              const lines = [];
              for (const c of convs) {
                const obj = activeR2.available ? await activeR2.getObjectJson(c.r2_key).catch(() => null) : null;
                if (obj?.data?.messages) {
                  lines.push(JSON.stringify({ conversation_id: c.conversation_id, platform: c.platform, model: c.model, messages: obj.data.messages }));
                }
              }
              if (activeR2.available) {
                await activeR2.putText(`lisa-beta/training-datasets/${ver}.jsonl`, lines.join("\n"));
              }
              const job = await activeStore.createTrainingJob({
                job_type: "prepare_dataset",
                status: "completed",
                dataset_version: ver,
                records_processed: lines.length,
                completed_at: new Date().toISOString(),
              });
              await activeStore.appendAuditLog({ admin_id: admin.username, action: "training.prepare_dataset", target: ver });
              return jsonResp({ ok: true, job }, 200, env, origin);
            }
            if (action === "evaluate") {
              const job = await activeStore.createTrainingJob({
                job_type: "evaluate",
                status: "completed",
                records_processed: convs.length,
                metrics: { evaluated_conversations: convs.length, secret_findings: detectSensitiveMaterial(JSON.stringify(convs)).length },
                completed_at: new Date().toISOString(),
              });
              await activeStore.appendAuditLog({ admin_id: admin.username, action: "training.evaluate", target: job.id });
              return jsonResp({ ok: true, job }, 200, env, origin);
            }
            if (action === "start_training_job") {
              const job = await activeStore.createTrainingJob({
                job_type: "fine_tune",
                status: "awaiting_approval",
                dataset_version: body?.dataset_version || `dataset-${convs.length}recs`,
                records_processed: convs.length,
              });
              await activeStore.appendAuditLog({ admin_id: admin.username, action: "training.queue_job", target: job.id });
              return jsonResp({ ok: true, job }, 200, env, origin);
            }
            if (action === "approve_job" && body?.job_id) {
              const job = await activeStore.updateTrainingJob(body.job_id, {
                status: "approved",
                approved_by: admin.username,
                approved_at: new Date().toISOString(),
              });
              await activeStore.appendAuditLog({ admin_id: admin.username, action: "training.approve", target: body.job_id });
              return jsonResp({ ok: true, job }, 200, env, origin);
            }
            return jsonResp({ error: "Invalid training action." }, 422, env, origin);
          }
        }

        if (path === "/api/v1/admin/monitoring" && request.method === "GET") {
          const [users, syncJobs, providers, failovers, settings, r2Stats] = await Promise.all([
            activeStore.listUsers(),
            activeStore.listSyncJobs({}),
            activeStore.getProviders(),
            activeStore.listFailoverEvents(15),
            activeStore.getAppSettings(),
            activeR2.getStorageStats(),
          ]);
          const appVersions = {};
          for (const u of users) {
            for (const d of u.devices || []) {
              const k = `${d.platform}:${d.app_version}`;
              appVersions[k] = (appVersions[k] || 0) + 1;
            }
          }
          return jsonResp(
            {
              worker: "healthy",
              r2: r2Stats,
              pc_sync: settings.pc_sync_heartbeat || { status: "awaiting_heartbeat" },
              failed_sync_jobs: syncJobs.filter((j) => j.status === "failed"),
              pending_sync_jobs: syncJobs.filter((j) => j.status === "pending").length,
              providers: providers.map(({ encrypted_api_key: _d, ...rest }) => rest),
              recent_failovers: failovers,
              app_version_distribution: appVersions,
            },
            200,
            env,
            origin
          );
        }

        if (path === "/api/v1/admin/audit-logs" && request.method === "GET") {
          return jsonResp({ audit_logs: await activeStore.listAuditLogs(100) }, 200, env, origin);
        }
      }

      return jsonResp({ error: "Route not found" }, 404, env, origin);
    },
  };
}

const defaultApp = createBetaWorkerApp();
export default defaultApp;
