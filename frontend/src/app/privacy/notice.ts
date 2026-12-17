/**
 * Static privacy notice data. `fields.json` is generated from the backend's PRIVACY_FIELDS
 * (backend/app/privacy/notice.py); tests/privacy-fields.test.mjs fails if they drift. Regenerate with:
 *   cd backend && uv run python -c "import json;from app.privacy.notice import privacy_fields_json as f;print(json.dumps(f(),indent=2))" > ../frontend/src/app/privacy/fields.json
 */
import fields from "./fields.json";

export type PrivacyField = {
  table: string;
  column: string;
  sql_type: string;
  why: string | null;
  encrypted: boolean;
  hashed: boolean;
  sent_to_ai: boolean;
  export: "full" | "count_only" | "never";
};

export const PRIVACY_FIELDS = fields as PrivacyField[];

/** Must match CONSENT_VERSION in backend/app/web/deps.py (checked by the test). */
export const CONSENT_VERSION = "2026-12-01";

export type TableInfo = { title: string; readers: string; retention: string; deletion: string };

const UNTIL_DELETED = "Kept until you delete it or delete your account. No automatic expiry.";
const ACCOUNT_DELETE = "Removed by Delete everything on the settings page.";

/** Who outside your own logged-in session can read each table, and how long it is kept. */
export const TABLES: Record<string, TableInfo> = {
  users: { title: "Account", readers: "Only you (logged in). No API key scope can read it.", retention: "Kept while your account exists.", deletion: ACCOUNT_DELETE },
  contacts: { title: "Contact details", readers: "You, and API keys with both profile:read and contact:read.", retention: UNTIL_DELETED, deletion: "Edit on the profile page, or Delete everything." },
  sources: { title: "Imports", readers: "Only you. No API key scope can read it. The uploaded file itself is never kept.", retention: UNTIL_DELETED, deletion: "Delete everything." },
  facts: { title: "Facts", readers: "You, and API keys with profile:read (verified, resume-visible facts only).", retention: UNTIL_DELETED, deletion: "Reject or edit on the profile page, or Delete everything." },
  profile_versions: { title: "Profile versions", readers: "You, and API keys with profile:read (the version number).", retention: UNTIL_DELETED, deletion: ACCOUNT_DELETE },
  resumes: { title: "Resumes", readers: "You, and API keys with resumes:read (or the key with resumes:write that created it).", retention: "Resumes are immutable; kept until you delete your account.", deletion: ACCOUNT_DELETE },
  form_answers: { title: "Private form answers", readers: "You, and only API keys with answers:read. Never printed on a resume.", retention: UNTIL_DELETED, deletion: "Clear on the settings page, or Delete everything." },
  api_keys: { title: "API keys", readers: "Only you. The key itself is shown once and never stored.", retention: "Kept (revoked keys too) until you delete your account.", deletion: "Revoke on the settings page; removed by Delete everything." },
  suggestions: { title: "Suggestions from other apps", readers: "You. API keys with suggestions:write can create them but not read them back.", retention: UNTIL_DELETED, deletion: "Reject on the settings page, or Delete everything." },
  ai_requests: { title: "AI usage", readers: "Only you (as counts in the export). Holds no personal content.", retention: UNTIL_DELETED, deletion: ACCOUNT_DELETE },
  interview_sessions: { title: "Interviews", readers: "Only you. No API key scope can read it.", retention: UNTIL_DELETED, deletion: ACCOUNT_DELETE },
  resume_quota: { title: "Daily resume quota", readers: "Nobody else. Counts only.", retention: UNTIL_DELETED, deletion: ACCOUNT_DELETE },
};

export const STORAGE = "Neon Postgres (managed, encrypted at rest by Neon), in the Neon project's cloud region";

export function groupByTable(list: PrivacyField[] = PRIVACY_FIELDS): [string, PrivacyField[]][] {
  const groups = new Map<string, PrivacyField[]>();
  for (const f of list) {
    if (!groups.has(f.table)) groups.set(f.table, []);
    groups.get(f.table)!.push(f);
  }
  return [...groups.entries()];
}

export function protection(f: PrivacyField): string {
  if (f.encrypted) return "Encrypted (Fernet)";
  if (f.hashed) return "One-way hash";
  return "Not encrypted";
}

export function exportLabel(f: PrivacyField): string {
  if (f.export === "never") return "Never exported (a hash is useless to you)";
  if (f.export === "count_only") return "Exported as counts";
  return "In the export";
}
