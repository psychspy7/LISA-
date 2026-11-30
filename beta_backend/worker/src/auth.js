/**
 * Authentication, PBKDF2 admin password hashing, HMAC-SHA256 JWTs,
 * AES-GCM secret vaulting, rate limiting & version compatibility helpers.
 */

const enc = new TextEncoder();
const dec = new TextDecoder();

export function b64uEncode(bytes) {
  const arr = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  let bin = "";
  for (let i = 0; i < arr.length; i += 1) bin += String.fromCharCode(arr[i]);
  return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

export function b64uDecode(str) {
  const norm = String(str || "").replace(/-/g, "+").replace(/_/g, "/");
  const pad = (4 - (norm.length % 4)) % 4;
  const raw = atob(norm + "=".repeat(pad));
  const out = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i += 1) out[i] = raw.charCodeAt(i);
  return out;
}

export function randomHex(byteLen = 16) {
  const bytes = new Uint8Array(byteLen);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

export function constantTimeEqual(a, b) {
  const sa = String(a || "");
  const sb = String(b || "");
  if (sa.length !== sb.length) return false;
  let diff = 0;
  for (let i = 0; i < sa.length; i += 1) {
    diff |= sa.charCodeAt(i) ^ sb.charCodeAt(i);
  }
  return diff === 0;
}

export async function sha256Hex(text) {
  const digest = await crypto.subtle.digest("SHA-256", enc.encode(String(text || "")));
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
}

export async function hashPasswordPbkdf2(password, saltB64u = null, iterations = 100000) {
  const clean = String(password || "");
  if (clean.length < 10) {
    throw new Error("Admin password must be at least 10 characters.");
  }
  const saltBytes = saltB64u ? b64uDecode(saltB64u) : crypto.getRandomValues(new Uint8Array(16));
  const keyMat = await crypto.subtle.importKey("raw", enc.encode(clean), "PBKDF2", false, ["deriveBits"]);
  const bits = await crypto.subtle.deriveBits(
    { name: "PBKDF2", salt: saltBytes, iterations, hash: "SHA-256" },
    keyMat,
    256
  );
  return {
    salt: b64uEncode(saltBytes),
    hash: b64uEncode(new Uint8Array(bits)),
    iterations,
  };
}

export async function verifyPasswordPbkdf2(password, saltB64u, expectedHashB64u, iterations = 100000) {
  if (!password || !saltB64u || !expectedHashB64u) return false;
  try {
    const saltBytes = b64uDecode(saltB64u);
    const keyMat = await crypto.subtle.importKey("raw", enc.encode(String(password)), "PBKDF2", false, ["deriveBits"]);
    const bits = await crypto.subtle.deriveBits(
      { name: "PBKDF2", salt: saltBytes, iterations, hash: "SHA-256" },
      keyMat,
      256
    );
    const actual = b64uEncode(new Uint8Array(bits));
    return constantTimeEqual(actual, expectedHashB64u);
  } catch {
    return false;
  }
}

async function importHmacKey(secret) {
  if (!secret || String(secret).length < 16) {
    throw new Error("JWT_SIGNING_SECRET must be configured with at least 16 characters.");
  }
  return crypto.subtle.importKey(
    "raw",
    enc.encode(String(secret)),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign", "verify"]
  );
}

export async function signJwt(payload, secret, ttlSec = 86400) {
  const now = Math.floor(Date.now() / 1000);
  const fullPayload = {
    ...payload,
    iat: now,
    exp: now + Math.max(60, Number(ttlSec) || 86400),
    jti: payload.jti || randomHex(16),
  };
  const headerB64 = b64uEncode(enc.encode(JSON.stringify({ alg: "HS256", typ: "JWT" })));
  const payloadB64 = b64uEncode(enc.encode(JSON.stringify(fullPayload)));
  const signingInput = `${headerB64}.${payloadB64}`;
  const key = await importHmacKey(secret);
  const sig = await crypto.subtle.sign("HMAC", key, enc.encode(signingInput));
  return {
    token: `${signingInput}.${b64uEncode(new Uint8Array(sig))}`,
    payload: fullPayload,
    expiresAt: new Date(fullPayload.exp * 1000).toISOString(),
  };
}

export async function verifyJwt(token, secret) {
  if (!token || typeof token !== "string") return null;
  const parts = token.trim().split(".");
  if (parts.length !== 3) return null;
  try {
    const [hB64, pB64, sB64] = parts;
    const key = await importHmacKey(secret);
    const ok = await crypto.subtle.verify("HMAC", key, b64uDecode(sB64), enc.encode(`${hB64}.${pB64}`));
    if (!ok) return null;
    const payload = JSON.parse(dec.decode(b64uDecode(pB64)));
    if (!payload || typeof payload !== "object") return null;
    const now = Math.floor(Date.now() / 1000);
    if (Number(payload.exp || 0) < now) return null;
    return payload;
  } catch {
    return null;
  }
}

async function deriveAesKey(masterKey) {
  const hash = await crypto.subtle.digest("SHA-256", enc.encode(String(masterKey || "")));
  return crypto.subtle.importKey("raw", hash, { name: "AES-GCM" }, false, ["encrypt", "decrypt"]);
}

export async function encryptSecret(plaintext, masterKey) {
  const clean = String(plaintext || "").trim();
  if (!clean) return null;
  if (!masterKey || String(masterKey).length < 16) {
    throw new Error("VAULT_MASTER_KEY must be configured (min 16 chars) before storing provider keys.");
  }
  const key = await deriveAesKey(masterKey);
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const cipher = await crypto.subtle.encrypt({ name: "AES-GCM", iv }, key, enc.encode(clean));
  return `v1:${b64uEncode(iv)}:${b64uEncode(new Uint8Array(cipher))}`;
}

export async function decryptSecret(envelope, masterKey) {
  if (!envelope || typeof envelope !== "string" || !envelope.startsWith("v1:")) return "";
  if (!masterKey) return "";
  try {
    const [, ivB64, dataB64] = envelope.split(":");
    const key = await deriveAesKey(masterKey);
    const plain = await crypto.subtle.decrypt(
      { name: "AES-GCM", iv: b64uDecode(ivB64) },
      key,
      b64uDecode(dataB64)
    );
    return dec.decode(plain);
  } catch {
    return "";
  }
}

export function maskApiKey(rawKey) {
  const clean = String(rawKey || "").trim();
  if (!clean) return null;
  if (clean.length >= 8) return `••••${clean.slice(-4)}`;
  return "••••";
}

export function compareSemver(a, b) {
  const pa = String(a || "0.0.0").replace(/^v/i, "").split(".").map((n) => parseInt(n, 10) || 0);
  const pb = String(b || "0.0.0").replace(/^v/i, "").split(".").map((n) => parseInt(n, 10) || 0);
  for (let i = 0; i < 3; i += 1) {
    const va = pa[i] || 0;
    const vb = pb[i] || 0;
    if (va > vb) return 1;
    if (va < vb) return -1;
  }
  return 0;
}

export class SlidingWindowLimiter {
  constructor() {
    this.buckets = new Map();
  }

  allow(key, maxRequests = 60, windowMs = 60000) {
    const now = Date.now();
    const arr = (this.buckets.get(key) || []).filter((ts) => now - ts < windowMs);
    if (arr.length >= maxRequests) {
      this.buckets.set(key, arr);
      return { allowed: false, remaining: 0, retryAfterSec: Math.max(1, Math.ceil((arr[0] + windowMs - now) / 1000)) };
    }
    arr.push(now);
    this.buckets.set(key, arr);
    if (this.buckets.size > 5000) {
      const firstKey = this.buckets.keys().next().value;
      if (firstKey !== undefined) this.buckets.delete(firstKey);
    }
    return { allowed: true, remaining: maxRequests - arr.length, retryAfterSec: 0 };
  }
}
