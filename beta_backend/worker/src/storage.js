/**
 * Structured Storage Repository for LISA Beta.
 *
 * - SupabaseStore: talks to Supabase PostgREST using server-side SUPABASE_SERVICE_ROLE_KEY.
 * - MemoryStore: deterministic in-memory store with identical interface for unit/integration tests
 *   and local Worker simulation when Supabase credentials are not yet configured.
 */

const DEFAULT_PROVIDERS = [
  {
    provider_name: "groq",
    enabled: true,
    maintenance_disabled: false,
    priority: 1,
    model_id: "llama-3.3-70b-versatile",
    timeout_ms: 15000,
    max_retries: 1,
    circuit_threshold: 3,
    circuit_cooldown_ms: 60000,
    extra_params: { temperature: 0.7, max_tokens: 1024, context_window: 131072, supports_streaming: true },
    encrypted_api_key: null,
    key_mask: null,
    health_status: "healthy",
    consecutive_failures: 0,
    circuit_open_until: null,
    last_error: null,
    last_checked_at: null,
    updated_at: new Date().toISOString(),
  },
  {
    provider_name: "cloudflare",
    enabled: true,
    maintenance_disabled: false,
    priority: 2,
    model_id: "@cf/meta/llama-3.3-70b-instruct-fp8-fast",
    timeout_ms: 20000,
    max_retries: 1,
    circuit_threshold: 3,
    circuit_cooldown_ms: 60000,
    extra_params: { temperature: 0.7, max_tokens: 768, context_window: 24000, supports_streaming: true },
    encrypted_api_key: null,
    key_mask: null,
    health_status: "healthy",
    consecutive_failures: 0,
    circuit_open_until: null,
    last_error: null,
    last_checked_at: null,
    updated_at: new Date().toISOString(),
  },
  {
    provider_name: "openrouter",
    enabled: true,
    maintenance_disabled: false,
    priority: 3,
    model_id: "openai/gpt-4o-mini",
    timeout_ms: 20000,
    max_retries: 1,
    circuit_threshold: 3,
    circuit_cooldown_ms: 60000,
    extra_params: { temperature: 0.7, max_tokens: 1024, context_window: 128000, supports_streaming: true },
    encrypted_api_key: null,
    key_mask: null,
    health_status: "healthy",
    consecutive_failures: 0,
    circuit_open_until: null,
    last_error: null,
    last_checked_at: null,
    updated_at: new Date().toISOString(),
  },
];

function nowIso() {
  return new Date().toISOString();
}

function makeUuid() {
  return crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

export class SupabaseStore {
  constructor(supabaseUrl, serviceRoleKey) {
    this.baseUrl = String(supabaseUrl || "").replace(/\/+$/, "");
    this.serviceKey = String(serviceRoleKey || "");
    this._lastConsentMs = 0;
  }

  _nextConsentIso() {
    const ms = Math.max(Date.now(), this._lastConsentMs + 1);
    this._lastConsentMs = ms;
    return new Date(ms).toISOString();
  }

  get available() {
    return Boolean(this.baseUrl && this.serviceKey);
  }

  async _req(method, path, { query = "", body = null, prefer = "return=representation" } = {}) {
    const url = `${this.baseUrl}/rest/v1/${path}${query ? `?${query}` : ""}`;
    const headers = {
      apikey: this.serviceKey,
      Authorization: `Bearer ${this.serviceKey}`,
      "Content-Type": "application/json",
    };
    if (prefer) headers.Prefer = prefer;
    const resp = await fetch(url, {
      method,
      headers,
      body: body !== null ? JSON.stringify(body) : undefined,
    });
    if (!resp.ok) {
      const txt = await resp.text().catch(() => "");
      throw new Error(`Supabase ${method} ${path} failed (${resp.status}): ${txt.slice(0, 250)}`);
    }
    if (resp.status === 204) return null;
    const text = await resp.text();
    return text ? JSON.parse(text) : null;
  }

  async ping() {
    try {
      await this._req("GET", "app_settings", { query: "select=setting_key&limit=1", prefer: "" });
      return { ok: true };
    } catch (err) {
      return { ok: false, error: err.message };
    }
  }

  async countAdmins() {
    const rows = await this._req("GET", "admin_users", { query: "select=id" });
    return (rows || []).length;
  }

  async createAdmin({ username, password_hash, password_salt, role = "superadmin" }) {
    const rows = await this._req("POST", "admin_users", {
      body: { username, password_hash, password_salt, role, is_active: true },
    });
    return rows?.[0] || null;
  }

  async getAdminByUsername(username) {
    const rows = await this._req("GET", "admin_users", {
      query: `username=eq.${encodeURIComponent(username)}&limit=1`,
    });
    return rows?.[0] || null;
  }

  async touchAdminLogin(adminId) {
    await this._req("PATCH", "admin_users", {
      query: `id=eq.${encodeURIComponent(adminId)}`,
      body: { last_login_at: nowIso() },
    });
  }

  async upsertUser({ external_user_ref, display_name = "Beta Tester", email = null }) {
    const existing = await this.getUserByRef(external_user_ref);
    if (existing) {
      const updated = await this._req("PATCH", "users", {
        query: `id=eq.${encodeURIComponent(existing.id)}`,
        body: {
          display_name: display_name || existing.display_name,
          ...(email ? { email } : {}),
          last_active_at: nowIso(),
        },
      });
      return updated?.[0] || existing;
    }
    const rows = await this._req("POST", "users", {
      body: { external_user_ref, display_name, email, account_status: "active", last_active_at: nowIso() },
    });
    return rows?.[0];
  }

  async getUserByRef(ref) {
    const rows = await this._req("GET", "users", {
      query: `external_user_ref=eq.${encodeURIComponent(ref)}&limit=1`,
    });
    return rows?.[0] || null;
  }

  async getUserById(id) {
    const rows = await this._req("GET", "users", {
      query: `id=eq.${encodeURIComponent(id)}&limit=1`,
    });
    return rows?.[0] || null;
  }

  async listUsers({ platform = "", search = "", status = "" } = {}) {
    let query = "order=created_at.desc&limit=200";
    if (status) query += `&account_status=eq.${encodeURIComponent(status)}`;
    const users = (await this._req("GET", "users", { query })) || [];
    const consents = (await this._req("GET", "beta_consents", { query: "order=consent_timestamp.desc&limit=500" })) || [];
    const devices = (await this._req("GET", "devices", { query: "order=last_seen_at.desc&limit=500" })) || [];

    const latestConsentByUser = new Map();
    for (const c of consents) {
      if (!latestConsentByUser.has(c.user_id)) latestConsentByUser.set(c.user_id, c);
    }
    const devicesByUser = new Map();
    for (const d of devices) {
      const list = devicesByUser.get(d.user_id) || [];
      list.push(d);
      devicesByUser.set(d.user_id, list);
    }

    let enriched = users.map((u) => ({
      ...u,
      latest_consent: latestConsentByUser.get(u.id) || null,
      devices: devicesByUser.get(u.id) || [],
    }));

    if (platform) {
      enriched = enriched.filter((u) => u.devices.some((d) => d.platform === platform) || u.latest_consent?.client_platform === platform);
    }
    if (search) {
      const q = search.toLowerCase();
      enriched = enriched.filter(
        (u) =>
          String(u.display_name || "").toLowerCase().includes(q) ||
          String(u.external_user_ref || "").toLowerCase().includes(q) ||
          String(u.id || "").toLowerCase().includes(q)
      );
    }
    return enriched;
  }

  async updateUserStatus(userId, accountStatus) {
    const rows = await this._req("PATCH", "users", {
      query: `id=eq.${encodeURIComponent(userId)}`,
      body: { account_status: accountStatus },
    });
    return rows?.[0] || null;
  }

  async upsertDevice({ user_id, device_fingerprint, platform, app_version }) {
    const rows = await this._req("GET", "devices", {
      query: `user_id=eq.${encodeURIComponent(user_id)}&device_fingerprint=eq.${encodeURIComponent(device_fingerprint)}&limit=1`,
    });
    if (rows?.[0]) {
      const updated = await this._req("PATCH", "devices", {
        query: `id=eq.${encodeURIComponent(rows[0].id)}`,
        body: { platform, app_version, device_status: "active", last_seen_at: nowIso() },
      });
      return updated?.[0] || rows[0];
    }
    const created = await this._req("POST", "devices", {
      body: { user_id, device_fingerprint, platform, app_version, device_status: "active", last_seen_at: nowIso() },
    });
    return created?.[0];
  }

  async recordConsent({ user_id, consent_status, consent_policy_version, client_platform, device_id = null, event_note = "" }) {
    const rows = await this._req("POST", "beta_consents", {
      body: {
        user_id,
        consent_status,
        consent_policy_version,
        consent_timestamp: this._nextConsentIso(),
        withdrawal_timestamp: consent_status === "withdrawn" ? nowIso() : null,
        client_platform,
        device_id,
        event_note,
      },
    });
    return rows?.[0];
  }

  async getLatestConsent(userId) {
    const rows = await this._req("GET", "beta_consents", {
      query: `user_id=eq.${encodeURIComponent(userId)}&order=consent_timestamp.desc&limit=1`,
    });
    return rows?.[0] || null;
  }

  async upsertConversationIndex(entry) {
    const existing = await this._req("GET", "conversation_index", {
      query: `user_id=eq.${encodeURIComponent(entry.user_id)}&conversation_id=eq.${encodeURIComponent(entry.conversation_id)}&limit=1`,
    });
    if (existing?.[0]) {
      const updated = await this._req("PATCH", "conversation_index", {
        query: `id=eq.${encodeURIComponent(existing[0].id)}`,
        body: { ...entry, updated_at: nowIso() },
      });
      return updated?.[0] || existing[0];
    }
    const rows = await this._req("POST", "conversation_index", {
      body: { ...entry, created_at: nowIso(), updated_at: nowIso() },
    });
    return rows?.[0];
  }

  async getConversationIndex(conversationId, userId = null) {
    let q = `conversation_id=eq.${encodeURIComponent(conversationId)}&limit=1`;
    if (userId) q += `&user_id=eq.${encodeURIComponent(userId)}`;
    const rows = await this._req("GET", "conversation_index", { query: q });
    return rows?.[0] || null;
  }

  async listConversations({ userId = "", platform = "", datePrefix = "", search = "", includeDeleted = false } = {}) {
    let q = "order=updated_at.desc&limit=300";
    if (userId) q += `&user_id=eq.${encodeURIComponent(userId)}`;
    if (platform) q += `&platform=eq.${encodeURIComponent(platform)}`;
    if (!includeDeleted) q += "&deleted_at=is.null";
    let rows = (await this._req("GET", "conversation_index", { query: q })) || [];
    if (datePrefix) rows = rows.filter((r) => String(r.created_at || "").startsWith(datePrefix));
    if (search) {
      const s = search.toLowerCase();
      rows = rows.filter(
        (r) =>
          String(r.conversation_id || "").toLowerCase().includes(s) ||
          String(r.model || "").toLowerCase().includes(s) ||
          String(r.user_id || "").toLowerCase().includes(s)
      );
    }
    return rows;
  }

  async updateConversationFlags(conversationId, patch, userId = null) {
    let q = `conversation_id=eq.${encodeURIComponent(conversationId)}`;
    if (userId) q += `&user_id=eq.${encodeURIComponent(userId)}`;
    const rows = await this._req("PATCH", "conversation_index", {
      query: q,
      body: { ...patch, updated_at: nowIso() },
    });
    return rows?.[0] || null;
  }

  async createSyncJob(job) {
    const rows = await this._req("POST", "sync_jobs", {
      body: {
        job_type: job.job_type,
        status: job.status || "pending",
        user_id: job.user_id || null,
        conversation_id: job.conversation_id || null,
        r2_key: job.r2_key || null,
        content_sha256: job.content_sha256 || null,
      },
    });
    return rows?.[0];
  }

  async listSyncJobs({ status = "", limit = 100 } = {}) {
    let q = `order=created_at.asc&limit=${limit}`;
    if (status) q += `&status=eq.${encodeURIComponent(status)}`;
    return (await this._req("GET", "sync_jobs", { query: q })) || [];
  }

  async ackSyncJob(jobId, { status = "completed", error_message = null } = {}) {
    const rows = await this._req("PATCH", "sync_jobs", {
      query: `id=eq.${encodeURIComponent(jobId)}`,
      body: {
        status,
        error_message,
        completed_at: status === "completed" ? nowIso() : null,
      },
    });
    return rows?.[0] || null;
  }

  async getProviders() {
    const cfgs = (await this._req("GET", "provider_configs", { query: "order=priority.asc" })) || [];
    const metrics = (await this._req("GET", "provider_metrics")) || [];
    const mMap = new Map(metrics.map((m) => [m.provider_name, m]));
    return cfgs.map((c) => ({ ...c, metrics: mMap.get(c.provider_name) || {} }));
  }

  async updateProvider(providerName, patch) {
    const rows = await this._req("PATCH", "provider_configs", {
      query: `provider_name=eq.${encodeURIComponent(providerName)}`,
      body: { ...patch, updated_at: nowIso() },
    });
    return rows?.[0] || null;
  }

  async recordProviderMetrics(providerName, { success, latencyMs = 0, promptTokens = 0, completionTokens = 0, failover = false }) {
    const rows = await this._req("GET", "provider_metrics", {
      query: `provider_name=eq.${encodeURIComponent(providerName)}&limit=1`,
    });
    const cur = rows?.[0] || {
      request_count: 0,
      success_count: 0,
      error_count: 0,
      total_latency_ms: 0,
      prompt_tokens: 0,
      completion_tokens: 0,
    };
    const next = {
      request_count: Number(cur.request_count || 0) + 1,
      success_count: Number(cur.success_count || 0) + (success ? 1 : 0),
      error_count: Number(cur.error_count || 0) + (success ? 0 : 1),
      total_latency_ms: Number(cur.total_latency_ms || 0) + Math.round(latencyMs),
      prompt_tokens: Number(cur.prompt_tokens || 0) + Number(promptTokens || 0),
      completion_tokens: Number(cur.completion_tokens || 0) + Number(completionTokens || 0),
      ...(failover ? { last_failover_at: nowIso() } : {}),
      updated_at: nowIso(),
    };
    await this._req("PATCH", "provider_metrics", {
      query: `provider_name=eq.${encodeURIComponent(providerName)}`,
      body: next,
    });
  }

  async recordFailoverEvent(ev) {
    const rows = await this._req("POST", "provider_failover_events", { body: ev });
    return rows?.[0] || null;
  }

  async listFailoverEvents(limit = 30) {
    return (await this._req("GET", "provider_failover_events", { query: `order=created_at.desc&limit=${limit}` })) || [];
  }

  async getAppSettings() {
    const rows = (await this._req("GET", "app_settings")) || [];
    const out = {};
    for (const r of rows) out[r.setting_key] = r.setting_value;
    return out;
  }

  async setAppSetting(key, value, updatedBy = "admin") {
    const existing = await this._req("GET", "app_settings", {
      query: `setting_key=eq.${encodeURIComponent(key)}&limit=1`,
    });
    if (existing?.[0]) {
      await this._req("PATCH", "app_settings", {
        query: `setting_key=eq.${encodeURIComponent(key)}`,
        body: { setting_value: value, updated_at: nowIso(), updated_by: updatedBy },
      });
    } else {
      await this._req("POST", "app_settings", {
        body: { setting_key: key, setting_value: value, updated_at: nowIso(), updated_by: updatedBy },
      });
    }
    return { setting_key: key, setting_value: value };
  }

  async listModelConfigs() {
    return (await this._req("GET", "model_configurations", { query: "order=version.desc&limit=50" })) || [];
  }

  async saveModelConfig({ model_name, provider, configuration, created_by = "admin" }) {
    const existing = await this.listModelConfigs();
    const nextVersion = existing.length ? Math.max(...existing.map((m) => Number(m.version || 0))) + 1 : 1;
    await this._req("PATCH", "model_configurations", {
      query: "is_active=eq.true",
      body: { is_active: false },
    });
    const rows = await this._req("POST", "model_configurations", {
      body: { version: nextVersion, model_name, provider, configuration, is_active: true, created_by, updated_at: nowIso() },
    });
    return rows?.[0] || null;
  }

  async rollbackModelConfig(version) {
    const rows = await this._req("GET", "model_configurations", {
      query: `version=eq.${Number(version)}&limit=1`,
    });
    if (!rows?.[0]) return null;
    await this._req("PATCH", "model_configurations", {
      query: "is_active=eq.true",
      body: { is_active: false },
    });
    const activated = await this._req("PATCH", "model_configurations", {
      query: `id=eq.${encodeURIComponent(rows[0].id)}`,
      body: { is_active: true, updated_at: nowIso() },
    });
    return activated?.[0] || rows[0];
  }

  async createTrainingJob(job) {
    const rows = await this._req("POST", "training_jobs", { body: job });
    return rows?.[0] || null;
  }

  async updateTrainingJob(jobId, patch) {
    const rows = await this._req("PATCH", "training_jobs", {
      query: `id=eq.${encodeURIComponent(jobId)}`,
      body: patch,
    });
    return rows?.[0] || null;
  }

  async listTrainingJobs(limit = 50) {
    return (await this._req("GET", "training_jobs", { query: `order=created_at.desc&limit=${limit}` })) || [];
  }

  async createDeletionRequest(req) {
    const rows = await this._req("POST", "deletion_requests", { body: req });
    return rows?.[0] || null;
  }

  async listDeletionRequests(limit = 100) {
    return (await this._req("GET", "deletion_requests", { query: `order=requested_at.desc&limit=${limit}` })) || [];
  }

  async updateDeletionRequest(reqId, patch) {
    const rows = await this._req("PATCH", "deletion_requests", {
      query: `id=eq.${encodeURIComponent(reqId)}`,
      body: patch,
    });
    return rows?.[0] || null;
  }

  async appendAuditLog({ admin_id, action, target, details = {} }) {
    const rows = await this._req("POST", "audit_logs", {
      body: { admin_id, action, target, details, timestamp: nowIso() },
    });
    return rows?.[0] || null;
  }

  async listAuditLogs(limit = 100) {
    return (await this._req("GET", "audit_logs", { query: `order=timestamp.desc&limit=${limit}` })) || [];
  }

  async revokeToken(jti, expiresAtIso) {
    await this._req("POST", "revoked_tokens", {
      body: { jti, expires_at: expiresAtIso, revoked_at: nowIso() },
      prefer: "resolution=ignore-duplicates",
    });
  }

  async isTokenRevoked(jti) {
    const rows = await this._req("GET", "revoked_tokens", {
      query: `jti=eq.${encodeURIComponent(jti)}&limit=1`,
    });
    return Boolean(rows?.[0]);
  }
}

export class MemoryStore {
  constructor() {
    this.admins = [];
    this.users = [];
    this.consents = [];
    this._consentSeq = 0;
    this._lastConsentMs = 0;
    this.devices = [];
    this.conversations = [];
    this.syncJobs = [];
    this.providers = DEFAULT_PROVIDERS.map((p) => ({ ...p, extra_params: { ...p.extra_params } }));
    this.metrics = new Map(
      DEFAULT_PROVIDERS.map((p) => [
        p.provider_name,
        {
          provider_name: p.provider_name,
          request_count: 0,
          success_count: 0,
          error_count: 0,
          total_latency_ms: 0,
          prompt_tokens: 0,
          completion_tokens: 0,
          last_failover_at: null,
        },
      ])
    );
    this.failoverEvents = [];
    this.appSettings = {};
    this.modelConfigs = [
      {
        id: makeUuid(),
        version: 1,
        model_name: "llama-3.3-70b-versatile",
        provider: "groq",
        configuration: { temperature: 0.7, max_tokens: 1024, system_prompt: "You are LISA, KITTY CORP's helpful AI companion." },
        is_active: true,
        created_by: "system",
        updated_at: nowIso(),
      },
    ];
    this.trainingJobs = [];
    this.deletionRequests = [];
    this.auditLogs = [];
    this.revokedTokens = new Set();
  }

  get available() {
    return true;
  }

  async ping() {
    return { ok: true, mode: "memory" };
  }

  async countAdmins() {
    return this.admins.length;
  }

  async createAdmin({ username, password_hash, password_salt, role = "superadmin" }) {
    if (this.admins.some((a) => a.username === username)) throw new Error("Admin username already exists.");
    const rec = { id: makeUuid(), username, password_hash, password_salt, role, is_active: true, created_at: nowIso(), last_login_at: null };
    this.admins.push(rec);
    return rec;
  }

  async getAdminByUsername(username) {
    return this.admins.find((a) => a.username === username) || null;
  }

  async touchAdminLogin(adminId) {
    const a = this.admins.find((x) => x.id === adminId);
    if (a) a.last_login_at = nowIso();
  }

  async upsertUser({ external_user_ref, display_name = "Beta Tester", email = null }) {
    let u = this.users.find((x) => x.external_user_ref === external_user_ref);
    if (u) {
      if (display_name) u.display_name = display_name;
      if (email) u.email = email;
      u.last_active_at = nowIso();
      return u;
    }
    u = { id: makeUuid(), external_user_ref, display_name, email, account_status: "active", created_at: nowIso(), last_active_at: nowIso() };
    this.users.push(u);
    return u;
  }

  async getUserByRef(ref) {
    return this.users.find((x) => x.external_user_ref === ref) || null;
  }

  async getUserById(id) {
    return this.users.find((x) => x.id === id) || null;
  }

  async listUsers({ platform = "", search = "", status = "" } = {}) {
    let list = this.users.map((u) => {
      const userConsents = this.consents.filter((c) => c.user_id === u.id).sort((a, b) => b.consent_timestamp.localeCompare(a.consent_timestamp));
      const userDevices = this.devices.filter((d) => d.user_id === u.id);
      return { ...u, latest_consent: userConsents[0] || null, devices: userDevices };
    });
    if (status) list = list.filter((u) => u.account_status === status);
    if (platform) list = list.filter((u) => u.devices.some((d) => d.platform === platform) || u.latest_consent?.client_platform === platform);
    if (search) {
      const q = search.toLowerCase();
      list = list.filter(
        (u) =>
          String(u.display_name || "").toLowerCase().includes(q) ||
          String(u.external_user_ref || "").toLowerCase().includes(q) ||
          String(u.id || "").toLowerCase().includes(q)
      );
    }
    return list;
  }

  async updateUserStatus(userId, accountStatus) {
    const u = this.users.find((x) => x.id === userId);
    if (!u) return null;
    u.account_status = accountStatus;
    return u;
  }

  async upsertDevice({ user_id, device_fingerprint, platform, app_version }) {
    let d = this.devices.find((x) => x.user_id === user_id && x.device_fingerprint === device_fingerprint);
    if (d) {
      d.platform = platform;
      d.app_version = app_version;
      d.device_status = "active";
      d.last_seen_at = nowIso();
      return d;
    }
    d = { id: makeUuid(), user_id, device_fingerprint, platform, app_version, device_status: "active", last_seen_at: nowIso(), created_at: nowIso() };
    this.devices.push(d);
    return d;
  }

  async recordConsent({ user_id, consent_status, consent_policy_version, client_platform, device_id = null, event_note = "" }) {
    const ms = Math.max(Date.now(), this._lastConsentMs + 1);
    this._lastConsentMs = ms;
    const ts = new Date(ms).toISOString();
    this._consentSeq += 1;
    const c = {
      id: makeUuid(),
      _seq: this._consentSeq,
      user_id,
      consent_status,
      consent_policy_version,
      consent_timestamp: ts,
      withdrawal_timestamp: consent_status === "withdrawn" ? ts : null,
      client_platform,
      device_id,
      event_note,
    };
    this.consents.push(c);
    return c;
  }

  async getLatestConsent(userId) {
    const list = this.consents
      .filter((c) => c.user_id === userId)
      .sort((a, b) => b.consent_timestamp.localeCompare(a.consent_timestamp) || (b._seq || 0) - (a._seq || 0));
    return list[0] || null;
  }

  async upsertConversationIndex(entry) {
    const existing = this.conversations.find((c) => c.user_id === entry.user_id && c.conversation_id === entry.conversation_id);
    if (existing) {
      Object.assign(existing, entry, { updated_at: nowIso() });
      return existing;
    }
    const created = { id: makeUuid(), review_status: "pending", excluded_from_training: false, deleted_at: null, ...entry, created_at: nowIso(), updated_at: nowIso() };
    this.conversations.push(created);
    return created;
  }

  async getConversationIndex(conversationId, userId = null) {
    return this.conversations.find((c) => c.conversation_id === conversationId && (!userId || c.user_id === userId)) || null;
  }

  async listConversations({ userId = "", platform = "", datePrefix = "", search = "", includeDeleted = false } = {}) {
    return this.conversations
      .filter((c) => (!userId || c.user_id === userId) && (!platform || c.platform === platform) && (includeDeleted || !c.deleted_at))
      .filter((c) => !datePrefix || String(c.created_at || "").startsWith(datePrefix))
      .filter((c) => !search || String(c.conversation_id || "").toLowerCase().includes(search.toLowerCase()) || String(c.model || "").toLowerCase().includes(search.toLowerCase()))
      .sort((a, b) => b.updated_at.localeCompare(a.updated_at));
  }

  async updateConversationFlags(conversationId, patch, userId = null) {
    const c = this.conversations.find((x) => x.conversation_id === conversationId && (!userId || x.user_id === userId));
    if (!c) return null;
    Object.assign(c, patch, { updated_at: nowIso() });
    return c;
  }

  async createSyncJob(job) {
    const rec = { id: makeUuid(), status: "pending", retry_count: 0, error_message: null, ...job, created_at: nowIso(), completed_at: null };
    this.syncJobs.push(rec);
    return rec;
  }

  async listSyncJobs({ status = "", limit = 100 } = {}) {
    return this.syncJobs.filter((j) => !status || j.status === status).slice(0, limit);
  }

  async ackSyncJob(jobId, { status = "completed", error_message = null } = {}) {
    const j = this.syncJobs.find((x) => x.id === jobId);
    if (!j) return null;
    j.status = status;
    j.error_message = error_message;
    if (status === "completed") j.completed_at = nowIso();
    return j;
  }

  async getProviders() {
    return this.providers
      .slice()
      .sort((a, b) => a.priority - b.priority)
      .map((p) => ({ ...p, metrics: this.metrics.get(p.provider_name) || {} }));
  }

  async updateProvider(providerName, patch) {
    const p = this.providers.find((x) => x.provider_name === providerName);
    if (!p) return null;
    Object.assign(p, patch, { updated_at: nowIso() });
    return p;
  }

  async recordProviderMetrics(providerName, { success, latencyMs = 0, promptTokens = 0, completionTokens = 0, failover = false }) {
    const m = this.metrics.get(providerName);
    if (!m) return;
    m.request_count += 1;
    if (success) m.success_count += 1;
    else m.error_count += 1;
    m.total_latency_ms += Math.round(latencyMs);
    m.prompt_tokens += Number(promptTokens || 0);
    m.completion_tokens += Number(completionTokens || 0);
    if (failover) m.last_failover_at = nowIso();
  }

  async recordFailoverEvent(ev) {
    const rec = { id: makeUuid(), ...ev, created_at: nowIso() };
    this.failoverEvents.unshift(rec);
    if (this.failoverEvents.length > 200) this.failoverEvents.length = 200;
    return rec;
  }

  async listFailoverEvents(limit = 30) {
    return this.failoverEvents.slice(0, limit);
  }

  async getAppSettings() {
    return { ...this.appSettings };
  }

  async setAppSetting(key, value) {
    this.appSettings[key] = value;
    return { setting_key: key, setting_value: value };
  }

  async listModelConfigs() {
    return this.modelConfigs.slice().sort((a, b) => b.version - a.version);
  }

  async saveModelConfig({ model_name, provider, configuration, created_by = "admin" }) {
    for (const m of this.modelConfigs) m.is_active = false;
    const nextVersion = this.modelConfigs.length ? Math.max(...this.modelConfigs.map((m) => m.version)) + 1 : 1;
    const rec = { id: makeUuid(), version: nextVersion, model_name, provider, configuration, is_active: true, created_by, updated_at: nowIso() };
    this.modelConfigs.push(rec);
    return rec;
  }

  async rollbackModelConfig(version) {
    const target = this.modelConfigs.find((m) => m.version === Number(version));
    if (!target) return null;
    for (const m of this.modelConfigs) m.is_active = false;
    target.is_active = true;
    target.updated_at = nowIso();
    return target;
  }

  async createTrainingJob(job) {
    const rec = { id: makeUuid(), status: "pending", records_processed: 0, metrics: {}, ...job, created_at: nowIso(), completed_at: null };
    this.trainingJobs.unshift(rec);
    return rec;
  }

  async updateTrainingJob(jobId, patch) {
    const j = this.trainingJobs.find((x) => x.id === jobId);
    if (!j) return null;
    Object.assign(j, patch);
    return j;
  }

  async listTrainingJobs(limit = 50) {
    return this.trainingJobs.slice(0, limit);
  }

  async createDeletionRequest(req) {
    const rec = { id: makeUuid(), status: "pending", ...req, requested_at: nowIso(), completed_at: null };
    this.deletionRequests.unshift(rec);
    return rec;
  }

  async listDeletionRequests(limit = 100) {
    return this.deletionRequests.slice(0, limit);
  }

  async updateDeletionRequest(reqId, patch) {
    const r = this.deletionRequests.find((x) => x.id === reqId);
    if (!r) return null;
    Object.assign(r, patch);
    return r;
  }

  async appendAuditLog({ admin_id, action, target, details = {} }) {
    const rec = { id: makeUuid(), admin_id, action, target, details, timestamp: nowIso() };
    this.auditLogs.unshift(rec);
    if (this.auditLogs.length > 500) this.auditLogs.length = 500;
    return rec;
  }

  async listAuditLogs(limit = 100) {
    return this.auditLogs.slice(0, limit);
  }

  async revokeToken(jti) {
    this.revokedTokens.add(jti);
  }

  async isTokenRevoked(jti) {
    return this.revokedTokens.has(jti);
  }
}
