/**
 * Cloudflare R2 Conversation Archive & Dataset Storage Layer (`lisa-beta/`).
 *
 * Key layout:
 * - lisa-beta/conversations/YYYY-MM-DD/<internal_user_id>/<conversation_id>.json
 * - lisa-beta/training-datasets/<version>.jsonl
 * - lisa-beta/exports/<export_id>.jsonl
 * - lisa-beta/metadata/<key>.json
 * - lisa-beta/audit-exports/<export_id>.json
 */
import { sha256Hex } from "./auth.js";

export function buildConversationKey(userId, conversationId, createdAtIso = new Date().toISOString()) {
  const datePart = String(createdAtIso).slice(0, 10).replace(/[^0-9-]/g, "") || "unknown-date";
  const safeUser = String(userId || "anon").replace(/[^a-zA-Z0-9_-]/g, "_");
  const safeConv = String(conversationId || "conv").replace(/[^a-zA-Z0-9_-]/g, "_");
  return `lisa-beta/conversations/${datePart}/${safeUser}/${safeConv}.json`;
}

export class R2Archive {
  constructor(bucket) {
    this.bucket = bucket;
  }

  get available() {
    return Boolean(this.bucket);
  }

  async putConversation(userId, conversationId, record) {
    if (!this.bucket) throw new Error("R2 bucket binding LISA_R2 is not configured.");
    const key = buildConversationKey(userId, conversationId, record.created_at);
    const jsonStr = JSON.stringify(record, null, 2);
    const sha256 = await sha256Hex(jsonStr);

    await this.bucket.put(key, jsonStr, {
      httpMetadata: { contentType: "application/json; charset=utf-8" },
      customMetadata: {
        user_id: String(userId),
        conversation_id: String(conversationId),
        sha256,
        schema_version: "1.0.1",
      },
    });

    return {
      key,
      sha256,
      byteSize: new TextEncoder().encode(jsonStr).byteLength,
    };
  }

  async getObjectJson(key) {
    if (!this.bucket) return null;
    const obj = await this.bucket.get(key);
    if (!obj) return null;
    const text = await obj.text();
    const actualSha = await sha256Hex(text);
    const expectedSha = obj.customMetadata?.sha256 || null;
    return {
      key,
      data: JSON.parse(text),
      rawText: text,
      sha256: actualSha,
      integrityOk: !expectedSha || expectedSha === actualSha,
      size: obj.size ?? new TextEncoder().encode(text).byteLength,
    };
  }

  async putText(key, content, contentType = "application/x-ndjson; charset=utf-8", customMetadata = {}) {
    if (!this.bucket) throw new Error("R2 bucket binding LISA_R2 is not configured.");
    const sha256 = await sha256Hex(content);
    await this.bucket.put(key, content, {
      httpMetadata: { contentType },
      customMetadata: { ...customMetadata, sha256 },
    });
    return { key, sha256, byteSize: new TextEncoder().encode(content).byteLength };
  }

  async deleteKey(key) {
    if (!this.bucket || !key) return false;
    await this.bucket.delete(key);
    return true;
  }

  async deleteByPrefix(prefix) {
    if (!this.bucket || !prefix) return 0;
    let deleted = 0;
    let cursor = undefined;
    do {
      const listed = await this.bucket.list({ prefix, cursor });
      const keys = (listed.objects || []).map((o) => o.key);
      if (keys.length > 0) {
        await this.bucket.delete(keys);
        deleted += keys.length;
      }
      cursor = listed.truncated ? listed.cursor : undefined;
    } while (cursor);
    return deleted;
  }

  async getStorageStats(prefix = "lisa-beta/") {
    if (!this.bucket) return { available: false, objectCount: 0, totalBytes: 0 };
    let objectCount = 0;
    let totalBytes = 0;
    let cursor = undefined;
    do {
      const listed = await this.bucket.list({ prefix, cursor });
      for (const obj of listed.objects || []) {
        objectCount += 1;
        totalBytes += Number(obj.size || 0);
      }
      cursor = listed.truncated ? listed.cursor : undefined;
    } while (cursor);
    return { available: true, objectCount, totalBytes };
  }
}
