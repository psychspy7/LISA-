/**
 * Secret & sensitive-information detection and configurable redaction for LISA Beta.
 */

const SECRET_PATTERNS = [
  { name: "openai_key", re: /\bsk-[A-Za-z0-9_-]{12,}\b/g },
  { name: "groq_key", re: /\bgsk_[A-Za-z0-9_-]{12,}\b/g },
  { name: "google_api_key", re: /\bAIza[A-Za-z0-9_-]{20,}\b/g },
  { name: "github_token", re: /\b(?:gh[pousr]_[A-Za-z0-9_]{12,}|github_pat_[A-Za-z0-9_]{12,})\b/g },
  { name: "aws_access_key", re: /\bAKIA[0-9A-Z]{16}\b/g },
  { name: "slack_token", re: /\bxox[baprs]-[A-Za-z0-9-]{10,}\b/g },
  { name: "hf_token", re: /\bhf_[A-Za-z0-9_-]{12,}\b/g },
  { name: "bearer_token", re: /\bBearer\s+[A-Za-z0-9._+/=-]{12,}/gi },
  { name: "kv_secret", re: /\b(?:api[_ -]?key|password|passphrase|secret[_ -]?key|private[_ -]?key)\s*[:=]\s*["']?[^\s"']{6,}/gi },
  { name: "jwt", re: /\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b/g },
];

const PII_PATTERNS = [
  { name: "email", re: /\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b/g },
  { name: "phone", re: /(?<!\d)(?:\+?\d{1,3}[\s.-]?)?(?:\(?\d{3}\)?[\s.-]?)\d{3}[\s.-]?\d{4}(?!\d)/g },
  { name: "card_number", re: /\b(?:\d[ -]*?){13,16}\b/g },
];

export function detectSensitiveMaterial(text, { includePii = false } = {}) {
  const input = String(text || "");
  if (!input) return [];
  const findings = [];
  for (const rule of SECRET_PATTERNS) {
    rule.re.lastIndex = 0;
    if (rule.re.test(input)) findings.push(rule.name);
  }
  if (includePii) {
    for (const rule of PII_PATTERNS) {
      rule.re.lastIndex = 0;
      if (rule.re.test(input)) findings.push(rule.name);
    }
  }
  return findings;
}

export function redactSensitiveText(text, { redactSecrets = true, redactPii = false } = {}) {
  let out = String(text || "");
  if (!out) return { text: "", redactedRules: [] };
  const rules = [];
  if (redactSecrets) {
    for (const rule of SECRET_PATTERNS) {
      rule.re.lastIndex = 0;
      if (rule.re.test(out)) {
        rules.push(rule.name);
        rule.re.lastIndex = 0;
        out = out.replace(rule.re, `[REDACTED:${rule.name.toUpperCase()}]`);
      }
    }
  }
  if (redactPii) {
    for (const rule of PII_PATTERNS) {
      rule.re.lastIndex = 0;
      if (rule.re.test(out)) {
        rules.push(rule.name);
        rule.re.lastIndex = 0;
        out = out.replace(rule.re, `[REDACTED:${rule.name.toUpperCase()}]`);
      }
    }
  }
  return { text: out, redactedRules: rules };
}
