-- LISA Beta Program — Structured Application Database Schema (Supabase / PostgreSQL)
-- Independent from any legacy KITTY AI database; service_role key stays strictly server-side.

create extension if not exists pgcrypto;

-- 1. Beta Users
create table if not exists public.users (
    id uuid primary key default gen_random_uuid(),
    external_user_ref text unique not null,
    display_name text not null default 'Beta Tester',
    email text,
    account_status text not null default 'active'
        check (account_status in ('active', 'suspended', 'deleted')),
    created_at timestamptz not null default now(),
    last_active_at timestamptz not null default now()
);
create index if not exists idx_users_status on public.users (account_status);
create index if not exists idx_users_last_active on public.users (last_active_at desc);

-- 2. Admin Accounts (PBKDF2-HMAC-SHA256 salted hashes; zero hardcoded defaults)
create table if not exists public.admin_users (
    id uuid primary key default gen_random_uuid(),
    username text unique not null,
    password_hash text not null,
    password_salt text not null,
    role text not null default 'admin' check (role in ('superadmin', 'admin')),
    is_active boolean not null default true,
    created_at timestamptz not null default now(),
    last_login_at timestamptz
);

-- 3. Explicit Beta Consents (Append-friendly audit trail + active state)
create table if not exists public.beta_consents (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references public.users(id) on delete cascade,
    consent_status text not null
        check (consent_status in ('pending', 'agreed', 'withdrawn', 'deleted')),
    consent_policy_version text not null,
    consent_timestamp timestamptz not null default now(),
    withdrawal_timestamp timestamptz,
    client_platform text not null
        check (client_platform in ('android', 'windows', 'macos', 'web')),
    device_id uuid,
    event_note text not null default ''
);
create index if not exists idx_beta_consents_user on public.beta_consents (user_id, consent_timestamp desc);
create index if not exists idx_beta_consents_status on public.beta_consents (consent_status, consent_policy_version);

-- 4. Registered Client Devices
create table if not exists public.devices (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references public.users(id) on delete cascade,
    device_fingerprint text not null,
    platform text not null check (platform in ('android', 'windows', 'macos', 'web')),
    app_version text not null,
    device_status text not null default 'active'
        check (device_status in ('active', 'revoked', 'blocked')),
    last_seen_at timestamptz not null default now(),
    created_at timestamptz not null default now(),
    unique (user_id, device_fingerprint)
);
create index if not exists idx_devices_platform on public.devices (platform, device_status);
create index if not exists idx_devices_user on public.devices (user_id);

-- 5. Application & Runtime Settings
create table if not exists public.app_settings (
    id uuid primary key default gen_random_uuid(),
    setting_key text unique not null,
    setting_value jsonb not null default '{}'::jsonb,
    updated_at timestamptz not null default now(),
    updated_by text not null default 'system'
);

-- 6. AI Provider Configurations & Circuit-Breaker State (Multi-Provider Router)
create table if not exists public.provider_configs (
    id uuid primary key default gen_random_uuid(),
    provider_name text unique not null
        check (provider_name in ('groq', 'cloudflare', 'openrouter')),
    enabled boolean not null default true,
    maintenance_disabled boolean not null default false,
    priority integer not null check (priority >= 1 and priority <= 100),
    model_id text not null,
    timeout_ms integer not null default 15000 check (timeout_ms >= 1000 and timeout_ms <= 60000),
    max_retries integer not null default 1 check (max_retries >= 0 and max_retries <= 5),
    circuit_threshold integer not null default 3 check (circuit_threshold >= 1 and circuit_threshold <= 20),
    circuit_cooldown_ms integer not null default 60000 check (circuit_cooldown_ms >= 5000 and circuit_cooldown_ms <= 600000),
    extra_params jsonb not null default '{}'::jsonb,
    encrypted_api_key text,
    key_mask text,
    health_status text not null default 'healthy'
        check (health_status in ('healthy', 'degraded', 'open', 'maintenance')),
    consecutive_failures integer not null default 0,
    circuit_open_until timestamptz,
    last_error text,
    last_checked_at timestamptz,
    updated_at timestamptz not null default now()
);

-- 7. Provider Metrics & Failover History
create table if not exists public.provider_metrics (
    id uuid primary key default gen_random_uuid(),
    provider_name text unique not null references public.provider_configs(provider_name) on delete cascade,
    request_count bigint not null default 0,
    success_count bigint not null default 0,
    error_count bigint not null default 0,
    total_latency_ms bigint not null default 0,
    prompt_tokens bigint not null default 0,
    completion_tokens bigint not null default 0,
    last_failover_at timestamptz,
    updated_at timestamptz not null default now()
);

create table if not exists public.provider_failover_events (
    id uuid primary key default gen_random_uuid(),
    from_provider text not null,
    to_provider text,
    reason text not null,
    status_code integer,
    latency_ms integer,
    created_at timestamptz not null default now()
);
create index if not exists idx_failover_created on public.provider_failover_events (created_at desc);

-- 8. Versioned Model Configurations (with rollback history)
create table if not exists public.model_configurations (
    id uuid primary key default gen_random_uuid(),
    version integer not null,
    model_name text not null,
    provider text not null,
    configuration jsonb not null default '{}'::jsonb,
    is_active boolean not null default false,
    created_by text not null default 'admin',
    updated_at timestamptz not null default now()
);
create index if not exists idx_model_cfg_active on public.model_configurations (is_active, version desc);

-- 9. Conversation Archive Index (Metadata in Supabase; full messages in R2)
create table if not exists public.conversation_index (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references public.users(id) on delete cascade,
    conversation_id text not null,
    r2_key text unique not null,
    content_sha256 text not null,
    platform text not null check (platform in ('android', 'windows', 'macos', 'web')),
    model text not null,
    provider text not null default 'unknown',
    app_version text not null,
    message_count integer not null default 0 check (message_count >= 0),
    byte_size bigint not null default 0 check (byte_size >= 0),
    review_status text not null default 'pending'
        check (review_status in ('pending', 'reviewed', 'flagged')),
    excluded_from_training boolean not null default false,
    deleted_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (user_id, conversation_id)
);
create index if not exists idx_conv_user_created on public.conversation_index (user_id, created_at desc);
create index if not exists idx_conv_platform on public.conversation_index (platform, created_at desc);

-- 10. Cloud-to-PC Synchronization Jobs
create table if not exists public.sync_jobs (
    id uuid primary key default gen_random_uuid(),
    job_type text not null check (job_type in ('ingest_sync', 'delete_propagate', 'dataset_export')),
    status text not null default 'pending'
        check (status in ('pending', 'in_progress', 'completed', 'failed')),
    user_id uuid references public.users(id) on delete set null,
    conversation_id text,
    r2_key text,
    content_sha256 text,
    retry_count integer not null default 0,
    error_message text,
    created_at timestamptz not null default now(),
    completed_at timestamptz
);
create index if not exists idx_sync_jobs_status on public.sync_jobs (status, created_at asc);

-- 11. Training Pipeline Jobs
create table if not exists public.training_jobs (
    id uuid primary key default gen_random_uuid(),
    job_type text not null check (job_type in ('prepare_dataset', 'evaluate', 'fine_tune')),
    status text not null default 'pending'
        check (status in ('pending', 'running', 'awaiting_approval', 'approved', 'completed', 'failed', 'rolled_back')),
    dataset_version text,
    model_version text,
    records_processed integer not null default 0,
    metrics jsonb not null default '{}'::jsonb,
    approved_by text,
    approved_at timestamptz,
    created_at timestamptz not null default now(),
    completed_at timestamptz,
    error_message text
);
create index if not exists idx_training_jobs_created on public.training_jobs (created_at desc);

-- 12. Deletion Requests
create table if not exists public.deletion_requests (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references public.users(id) on delete cascade,
    scope text not null default 'all' check (scope in ('all', 'conversation')),
    target_id text,
    status text not null default 'pending'
        check (status in ('pending', 'processing', 'completed', 'failed')),
    requested_at timestamptz not null default now(),
    completed_at timestamptz
);
create index if not exists idx_deletion_requests_status on public.deletion_requests (status, requested_at desc);

-- 13. Immutable Admin Audit Logs
create table if not exists public.audit_logs (
    id uuid primary key default gen_random_uuid(),
    admin_id text not null,
    action text not null,
    target text not null,
    details jsonb not null default '{}'::jsonb,
    timestamp timestamptz not null default now()
);
create index if not exists idx_audit_logs_ts on public.audit_logs (timestamp desc);

-- 14. Revoked Tokens (Session invalidation across Worker isolates)
create table if not exists public.revoked_tokens (
    jti text primary key,
    expires_at timestamptz not null,
    revoked_at timestamptz not null default now()
);

-- ---------------------------------------------------------------------------
-- Row Level Security (RLS) — Default Deny for anon/authenticated PostgREST
-- All LISA Beta clients talk exclusively through the Cloudflare Worker Gateway.
-- ---------------------------------------------------------------------------
alter table public.users enable row level security;
alter table public.admin_users enable row level security;
alter table public.beta_consents enable row level security;
alter table public.devices enable row level security;
alter table public.app_settings enable row level security;
alter table public.provider_configs enable row level security;
alter table public.provider_metrics enable row level security;
alter table public.provider_failover_events enable row level security;
alter table public.model_configurations enable row level security;
alter table public.conversation_index enable row level security;
alter table public.sync_jobs enable row level security;
alter table public.training_jobs enable row level security;
alter table public.deletion_requests enable row level security;
alter table public.audit_logs enable row level security;
alter table public.revoked_tokens enable row level security;

-- Public non-secret read-only policy only for active model metadata if ever queried directly
drop policy if exists "deny_anon_all_users" on public.users;
create policy "deny_anon_all_users" on public.users for all to anon, authenticated using (false) with check (false);
create policy "deny_anon_admin_users" on public.admin_users for all to anon, authenticated using (false) with check (false);
create policy "deny_anon_consents" on public.beta_consents for all to anon, authenticated using (false) with check (false);
create policy "deny_anon_devices" on public.devices for all to anon, authenticated using (false) with check (false);
create policy "deny_anon_settings" on public.app_settings for all to anon, authenticated using (false) with check (false);
create policy "deny_anon_providers" on public.provider_configs for all to anon, authenticated using (false) with check (false);
create policy "deny_anon_provider_metrics" on public.provider_metrics for all to anon, authenticated using (false) with check (false);
create policy "deny_anon_failovers" on public.provider_failover_events for all to anon, authenticated using (false) with check (false);
create policy "deny_anon_models" on public.model_configurations for all to anon, authenticated using (false) with check (false);
create policy "deny_anon_conv_index" on public.conversation_index for all to anon, authenticated using (false) with check (false);
create policy "deny_anon_sync_jobs" on public.sync_jobs for all to anon, authenticated using (false) with check (false);
create policy "deny_anon_training_jobs" on public.training_jobs for all to anon, authenticated using (false) with check (false);
create policy "deny_anon_deletions" on public.deletion_requests for all to anon, authenticated using (false) with check (false);
create policy "deny_anon_audit_logs" on public.audit_logs for all to anon, authenticated using (false) with check (false);
create policy "deny_anon_revoked" on public.revoked_tokens for all to anon, authenticated using (false) with check (false);

-- Seed default multi-provider routing priority: Groq -> Cloudflare Workers AI -> OpenRouter
insert into public.provider_configs (provider_name, enabled, maintenance_disabled, priority, model_id, timeout_ms, max_retries, circuit_threshold, circuit_cooldown_ms)
values
    ('groq', true, false, 1, 'llama-3.3-70b-versatile', 15000, 1, 3, 60000),
    ('cloudflare', true, false, 2, '@cf/meta/llama-3.3-70b-instruct-fp8-fast', 20000, 1, 3, 60000),
    ('openrouter', true, false, 3, 'openai/gpt-4o-mini', 20000, 1, 3, 60000)
on conflict (provider_name) do nothing;

insert into public.provider_metrics (provider_name)
values ('groq'), ('cloudflare'), ('openrouter')
on conflict (provider_name) do nothing;
