/**
 * In-browser fake of the private /app API for MOCK mode (NEXT_PUBLIC_API_MOCK, default on until the backend
 * routes land). State lives in memory only and resets on a full page reload. All data is fictional: facts
 * come from fixtures/candidates/dev4y_rahul (via scripts/gen-mock-data.mjs), contact details use example.com
 * hosts and the unassigned +91 0... range.
 *
 * Two demo accounts:
 * - "Log in" with any email and a 10+ character password opens the demo candidate, who has already
 *   imported 5 sources and reviewed some facts.
 * - "Sign up" opens an empty account with no consent, so the consent notice and imports can be tried.
 *
 * Imports do not read the uploaded file: they return the fixture candidate's facts for that kind of source.
 *
 * Wave 3: the interview (mock/interview.ts), JobPulse jobs (mock/jobs.json, from the fictional jobpulse-stub
 * data) and tailoring (mock/tailor.ts, with one planted inflated line that the honesty checks drop). The demo
 * candidate starts with one earlier resume so the version list is not empty.
 */
import type { ApiRequest, ApiResponse } from "../http";
import type {
  Answers,
  ApiErrorBody,
  ApiKey,
  ApiKeyCreated,
  ApiScope,
  AppMeta,
  Contact,
  Fact,
  FactCreate,
  FactUpdate,
  ImportResult,
  InterviewAnswer,
  Job,
  Me,
  Resume,
  Source,
  Suggestion,
} from "../types";
import { answerTurn, chooseQueue, exportSession, firstTurn, publicProposal, startInterview, type MockInterview } from "./interview";
import jobsSeed from "./jobs.json";
import { buildPdf, resumeLinesForPdf } from "./pdf";
import seed from "./rahul.json";
import { sha256Hex } from "./sha256";
import { jobKeywords, keywordsIn, tailor } from "./tailor";

const CONSENT_VERSION = "2026-12-01";
/** NEXT_PUBLIC_MOCK_AI_PROVIDER=none|ollama|claude picks the AI mode the mock reports (default claude). */
const AI_PROVIDER: AppMeta["ai_provider"] = (() => {
  const v = process.env.NEXT_PUBLIC_MOCK_AI_PROVIDER;
  return v === "none" || v === "ollama" ? v : "claude";
})();
const SCOPES: ApiScope[] = [
  "profile:read",
  "contact:read",
  "resumes:write",
  "resumes:read",
  "answers:read",
  "suggestions:write",
];

type AccountKind = "demo" | "fresh";

type Db = {
  me: Me;
  contact: Contact | null;
  contactUpdatedAt: string | null;
  answers: Answers;
  sources: Source[];
  facts: Fact[];
  keys: ApiKey[];
  suggestions: Suggestion[];
  profileVersion: number;
  updatedAt: string;
  resumes: Resume[];
  interviews: Record<string, MockInterview>;
  resumesToday: { day: string; n: number };
};

const JOBS = jobsSeed.jobs as Job[];
const JOBS_PAGE = 4;
const RESUMES_PER_DAY = 20;

const SEED_FACTS = seed.facts as Fact[];
const SEED_SOURCES = seed.sources as Source[];

const dbs: Partial<Record<AccountKind, Db>> = {};
const liveTokens = new Map<string, AccountKind>();
const deadTokens = new Set<string>();
let counter = 0;

function now(): string {
  return new Date().toISOString().replace(/\.\d{3}Z$/, "Z");
}

function rid(prefix: string): string {
  counter += 1;
  const rand = Math.random().toString(36).slice(2, 8);
  return `${prefix}_${rand}${counter}`;
}

function clone<T>(v: T): T {
  return JSON.parse(JSON.stringify(v)) as T;
}

function emptyAnswers(createdAt: string): Answers {
  return {
    notice_period_days: null,
    current_ctc_lpa: null,
    expected_ctc_lpa: null,
    preferred_cities: [],
    relocation: null,
    work_authorization: null,
    updated_at: createdAt,
  };
}

function hoursAgo(h: number): string {
  return new Date(Date.now() - h * 3600_000).toISOString().replace(/\.\d{3}Z$/, "Z");
}

function demoDb(): Db {
  const facts = clone(SEED_FACTS);
  return {
    me: {
      id: "usr_demo_rahul",
      created_at: "2026-12-16T05:30:00Z",
      consent: { version: CONSENT_VERSION, consent_at: "2026-12-16T05:32:41Z" },
      consent_current: true,
    },
    contact: clone(seed.contact) as Contact,
    contactUpdatedAt: "2026-12-16T05:44:52Z",
    answers: clone(seed.answers) as Answers,
    sources: clone(SEED_SOURCES),
    facts,
    keys: [
      {
        id: "key_8f3a",
        name: "ApplyPilot daily job",
        prefix: "pcv_live_8f3",
        scopes: ["profile:read", "resumes:read", "resumes:write", "suggestions:write"],
        created_at: "2026-12-17T03:10:00Z",
        last_used_at: hoursAgo(2),
        revoked_at: null,
      },
      {
        id: "key_c21d",
        name: "ApplyPilot form answers",
        prefix: "pcv_live_c21",
        scopes: ["answers:read"],
        created_at: "2026-12-17T03:12:00Z",
        last_used_at: null,
        revoked_at: null,
      },
      {
        id: "key_47be",
        name: "Claude Desktop, read-only",
        prefix: "pcv_live_47b",
        scopes: ["profile:read", "resumes:read"],
        created_at: "2026-12-15T10:00:00Z",
        last_used_at: hoursAgo(26),
        revoked_at: null,
      },
      {
        id: "key_09aa",
        name: "Old test key",
        prefix: "pcv_live_09a",
        scopes: ["profile:read", "contact:read"],
        created_at: "2026-12-10T08:00:00Z",
        last_used_at: "2026-12-12T09:30:00Z",
        revoked_at: "2026-12-12T11:00:00Z",
      },
    ],
    suggestions: [
      {
        id: "sug_kafka",
        status: "pending",
        fact: { type: "skill", text: "Apache Kafka", skills: ["Apache Kafka"] },
        reason: "The job jp_nbitc_sbe asked for it.",
        from_app: "applypilot",
        key_name: "ApplyPilot daily job",
        created_at: "2026-12-17T07:55:00Z",
      },
      {
        id: "sug_oncall",
        status: "pending",
        fact: {
          type: "bullet",
          text: "Handled on-call incidents for the payment status API, 1 week every month.",
          organization: "Rupeeline Technologies Pvt Ltd",
          title: "Backend Engineer",
          metrics: [{ value: 1, unit: "week per month" }],
          // Not in the text: the UI must show it and leave it unticked until the candidate opts in.
          skills: ["PagerDuty"],
        },
        reason: "The candidate described this while answering a cover-letter question.",
        from_app: "applypilot",
        key_name: "ApplyPilot daily job",
        created_at: "2026-12-17T08:02:00Z",
      },
    ],
    profileVersion: 7,
    updatedAt: "2026-12-17T06:00:00Z",
    resumes: [],
    interviews: {},
    resumesToday: { day: "", n: 0 },
  };
}

/** The demo candidate's earlier resume: a pasted job, made before the latest profile change. */
function seedResume(db: Db): void {
  const text =
    "Backend Developer, Payments (startup, Bengaluru). 3-6 years. Must have: Java, Spring Boot, PostgreSQL, REST APIs. Good to have: Redis, Docker, AWS.";
  const out = tailor({
    id: "res_" + "5e3d7a1c9b2f4e6d8a0c1b3d5f7e9a2c",
    at: "2026-12-16T10:05:00Z",
    profileVersion: 6,
    provider: "none",
    facts: db.facts,
    audience: "startup",
    maxPages: 1,
    job: {
      ref: { source: "pasted", job_id: null, title: "Backend Developer, Payments", company_name: null, description_sha256: sha256Hex(text) },
      text,
      keywords: keywordsIn(text, []),
    },
  });
  if (out.ok) db.resumes.push(out.resume);
}

function freshDb(): Db {
  const at = now();
  return {
    me: { id: rid("usr"), created_at: at, consent: null, consent_current: false },
    contact: null,
    contactUpdatedAt: null,
    answers: emptyAnswers(at),
    sources: [],
    facts: [],
    keys: [],
    suggestions: [],
    profileVersion: 0,
    updatedAt: at,
    resumes: [],
    interviews: {},
    resumesToday: { day: "", n: 0 },
  };
}

function getDb(kind: AccountKind): Db {
  let db = dbs[kind];
  if (!db) {
    db = kind === "demo" ? demoDb() : freshDb();
    if (kind === "demo") seedResume(db);
    dbs[kind] = db;
  }
  return db;
}

// ---------------------------------------------------------------- responses

function json(status: number, body: unknown, headers: Record<string, string> = {}): ApiResponse {
  return {
    status,
    headers: new Headers({ "Content-Type": "application/json", ...headers }),
    body,
  };
}

function noContent(): ApiResponse {
  return { status: 204, headers: new Headers(), body: null };
}

function fail(
  status: number,
  error: ApiErrorBody["error"],
  message: string,
  extra: Partial<ApiErrorBody> = {},
): ApiResponse {
  const headers: Record<string, string> = {};
  if (status === 401) headers["WWW-Authenticate"] = 'Bearer realm="proofcv-app"';
  return json(status, { error, message, ...extra }, headers);
}

function validation(field: string, message: string): ApiResponse {
  return fail(422, "validation_error", "The request has invalid fields.", {
    fields: [{ field, message }],
  });
}

const NO_STORE = { "Cache-Control": "no-store" };
const PRIVATE = { "Cache-Control": "private, no-cache" };

// ---------------------------------------------------------------- helpers

const CONTACT_PATTERNS = [
  /[\w.+-]+@[\w-]+\.[\w.-]+/, // email
  /(\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}\b/, // Indian mobile
  /\+\d[\d\s-]{8,}\d/, // international phone
  /https?:\/\/\S+/i, // any URL (profile links belong in contact details)
  /\b(linkedin|github)\.com\/\S+/i,
];

function looksLikeContact(s: string | null | undefined): boolean {
  return !!s && CONTACT_PATTERNS.some((re) => re.test(s));
}

function sessionFor(kind: AccountKind, db: Db) {
  const token = `mock.${kind}.${rid("tok")}`;
  liveTokens.set(token, kind);
  const expires = new Date(Date.now() + 8 * 60 * 60 * 1000).toISOString().replace(/\.\d{3}Z$/, "Z");
  return { token, token_type: "Bearer" as const, expires_at: expires, user: db.me };
}

function kindFromToken(token: string | null): AccountKind | null {
  if (!token || deadTokens.has(token)) return null;
  const known = liveTokens.get(token);
  if (known) return known;
  // After a full reload the in-memory token map is empty; accept well-formed mock tokens again.
  const m = /^mock\.(demo|fresh)\./.exec(token);
  if (m) {
    const kind = m[1] as AccountKind;
    liveTokens.set(token, kind);
    return kind;
  }
  return null;
}

function bump(db: Db) {
  db.profileVersion += 1;
  db.updatedAt = now();
}

function sortFacts(facts: Fact[]): Fact[] {
  const unverified = facts
    .filter((f) => f.status === "unverified")
    .sort((a, b) => a.confidence - b.confidence || a.id.localeCompare(b.id));
  const rest = facts
    .filter((f) => f.status !== "unverified")
    .sort((a, b) => b.created_at.localeCompare(a.created_at) || a.id.localeCompare(b.id));
  return [...unverified, ...rest];
}

// The contract's request schemas have additionalProperties: false; the mock rejects the same way.
const FACT_UPDATE_KEYS = new Set(["type", "text", "organization", "title", "start_date", "end_date", "metrics", "skills", "visibility"]);
const FACT_CREATE_KEYS = new Set([...FACT_UPDATE_KEYS, "evidence_quote"]);
const FACT_TYPES = new Set(["role", "bullet", "skill", "education", "project", "certification", "award", "language"]);
const CONTACT_KEYS = ["name", "city", "phone", "email", "linkedin_url", "github_url", "portfolio_url"] as const;

function unknownKey(body: Record<string, unknown>, allowed: Set<string>): ApiResponse | null {
  const extra = Object.keys(body).find((k) => !allowed.has(k));
  return extra ? validation(extra, "This field cannot be set here.") : null;
}

function isMetric(m: unknown): m is { value: number; unit: string } {
  return isObject(m) && Object.keys(m).every((k) => k === "value" || k === "unit") &&
    typeof m.value === "number" && Number.isFinite(m.value) && typeof m.unit === "string";
}

function checkFactFields(body: FactCreate | FactUpdate): ApiResponse | null {
  if (body.type !== undefined && !FACT_TYPES.has(body.type)) return validation("type", "Choose a fact type.");
  if (body.visibility !== undefined && body.visibility !== "resume" && body.visibility !== "private") {
    return validation("visibility", "Use resume or private.");
  }
  if (body.metrics !== undefined && (!Array.isArray(body.metrics) || !body.metrics.every(isMetric))) {
    return validation("metrics", "Each number needs a numeric value and a unit.");
  }
  if (body.skills !== undefined && (!Array.isArray(body.skills) || body.skills.some((x) => typeof x !== "string"))) {
    return validation("skills", "Skills are a list of names.");
  }
  for (const field of ["organization", "title"] as const) {
    const v = body[field];
    if (v != null && (typeof v !== "string" || v.length > 200)) return validation(field, "Up to 200 characters.");
  }
  const quote = (body as FactCreate).evidence_quote;
  if (quote !== undefined) {
    if (typeof quote !== "string" || quote.trim().length < 1 || quote.length > 1000) {
      return validation("evidence_quote", "Write between 1 and 1,000 characters, or leave it out.");
    }
    if (looksLikeContact(quote)) {
      return validation("evidence_quote", "Contact details (email, phone, links) go in your contact details, not in evidence.");
    }
  }
  if (body.text !== undefined && (body.text.trim().length < 1 || body.text.length > 1000)) {
    return validation("text", "Write between 1 and 1,000 characters.");
  }
  for (const field of ["text", "organization", "title"] as const) {
    if (looksLikeContact(body[field])) {
      return validation(field, "Contact details (email, phone, links) go in your contact details, not in a fact.");
    }
  }
  for (const field of ["start_date", "end_date"] as const) {
    const v = body[field];
    if (v && !/^\d{4}-(0[1-9]|1[0-2])$/.test(v)) return validation(field, "Use a month: YYYY-MM.");
  }
  if (body.skills?.some((s) => s.trim().length < 1 || s.length > 100)) {
    return validation("skills", "Each skill is 1 to 100 characters.");
  }
  return null;
}

type ImportKind = "pdf" | "docx" | "linkedin" | "github" | "braindump";
const SEED_SOURCE_FOR: Record<ImportKind, string> = {
  pdf: "src_pdf_2025",
  docx: "src_docx_2023",
  linkedin: "src_linkedin",
  github: "src_github",
  braindump: "src_braindump",
};

function runImport(db: Db, kind: ImportKind, label: string): ImportResult {
  const sourceId = rid("src");
  const templates = SEED_FACTS.filter((f) => f.source_id === SEED_SOURCE_FOR[kind]);
  const seen = new Set(db.facts.map((f) => f.text.trim().toLowerCase()));
  const added: Fact[] = [];
  let merged = 0;
  const at = now();
  for (const t of templates) {
    const key = t.text.trim().toLowerCase();
    if (seen.has(key)) {
      merged += 1;
      continue;
    }
    seen.add(key);
    const idTaken = db.facts.some((f) => f.id === t.id);
    added.push({
      ...clone(t),
      id: idTaken ? rid(t.id) : t.id,
      status: "unverified",
      verified_at: null,
      source_id: sourceId,
      created_at: at,
    });
  }
  db.facts.push(...added);
  db.sources.unshift({ id: sourceId, kind, label, fact_count: added.length, created_at: at });
  if (!db.contact) {
    db.contact = clone(seed.contact) as Contact;
    db.contactUpdatedAt = at;
  }
  const result: ImportResult = {
    source_id: sourceId,
    facts_found: added.length,
    facts: added,
    merged,
    warnings: [],
    private_answers_suggested: {},
  };
  if (kind === "github") {
    result.warnings.push("Skipped 1 forked repository (awesome-java-notes): forks are not your own work.");
  }
  if (kind === "pdf") {
    // Resumes often state a notice period; it is offered as a private answer, never a fact.
    result.private_answers_suggested = { notice_period_days: (seed.answers as Answers).notice_period_days };
  }
  if (kind === "braindump") {
    const a = seed.answers as Answers;
    result.private_answers_suggested = {
      notice_period_days: a.notice_period_days,
      current_ctc_lpa: a.current_ctc_lpa,
      expected_ctc_lpa: a.expected_ctc_lpa,
      preferred_cities: a.preferred_cities,
      relocation: a.relocation,
      work_authorization: a.work_authorization,
    };
  }
  return result;
}

function exportJsonResume(db: Db) {
  const ok = db.facts.filter((f) => f.status === "verified" && f.visibility === "resume");
  const c = db.contact;
  const profiles = [
    c?.linkedin_url ? { network: "LinkedIn", url: c.linkedin_url } : null,
    c?.github_url ? { network: "GitHub", url: c.github_url } : null,
    c?.portfolio_url ? { network: "Portfolio", url: c.portfolio_url } : null,
  ].filter(Boolean);
  const roles = ok.filter((f) => f.type === "role" && f.title);
  return {
    basics: {
      ...(c?.name ? { name: c.name } : {}),
      ...(c?.email ? { email: c.email } : {}),
      ...(c?.phone ? { phone: c.phone } : {}),
      ...(c?.city ? { location: { city: c.city } } : {}),
      profiles,
    },
    work: roles.map((r) => ({
      name: r.organization,
      position: r.title,
      ...(r.start_date ? { startDate: r.start_date } : {}),
      ...(r.end_date ? { endDate: r.end_date } : {}),
      highlights: ok
        .filter((b) => b.type === "bullet" && b.organization === r.organization && b.title === r.title)
        .map((b) => b.text),
    })),
    education: ok
      .filter((f) => f.type === "education")
      .map((f) => ({ institution: f.organization, studyType: f.title, summary: f.text })),
    skills: Array.from(new Set(ok.filter((f) => f.type === "skill").flatMap((f) => f.skills))).map((name) => ({ name })),
    projects: ok.filter((f) => f.type === "project").map((f) => ({ name: f.title ?? f.text, description: f.text })),
    awards: ok.filter((f) => f.type === "award").map((f) => ({ title: f.text, awarder: f.organization })),
    certificates: ok
      .filter((f) => f.type === "certification")
      .map((f) => ({ name: f.title ?? f.text, issuer: f.organization, ...(f.start_date ? { date: f.start_date } : {}) })),
    languages: ok.filter((f) => f.type === "language").map((f) => ({ language: f.text })),
    meta: { version: "v1.0.0", lastModified: db.updatedAt },
  };
}

function exportRaw(db: Db) {
  return {
    exported_at: now(),
    profile_version: db.profileVersion,
    account: db.me,
    contact: db.contact,
    answers: db.answers,
    sources: db.sources.map((s) => ({ ...s, extracted_text: null })),
    facts: db.facts,
    resumes: db.resumes,
    suggestions: db.suggestions,
    api_keys: db.keys,
    interview_sessions: Object.values(db.interviews).map(exportSession),
  };
}

function randomKey(): string {
  const bytes = new Uint8Array(32);
  crypto.getRandomValues(bytes);
  let s = "";
  bytes.forEach((b) => (s += String.fromCharCode(b)));
  return "pcv_live_" + btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

// ---------------------------------------------------------------- router

function isObject(v: unknown): v is Record<string, unknown> {
  return !!v && typeof v === "object" && !Array.isArray(v);
}

function fileFrom(form: FormData | undefined): File | null {
  const f = form?.get("file");
  return f instanceof File ? f : null;
}

function handle(req: ApiRequest): ApiResponse {
  const { method, path } = req;
  const body = req.json;

  // ---- unauthenticated
  if (path === "/app/auth/signup" || path === "/app/auth/login") {
    if (method !== "POST") return fail(404, "not_found", "No such route.");
    if (!isObject(body) || typeof body.email !== "string" || typeof body.password !== "string") {
      return validation("email", "Enter an email and a password.");
    }
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(body.email.trim())) return validation("email", "Enter a valid email address.");
    if (body.password.length < 10) return validation("password", "Use at least 10 characters.");
    if (path === "/app/auth/signup") {
      dbs.fresh = freshDb();
      return json(201, sessionFor("fresh", dbs.fresh), NO_STORE);
    }
    return json(200, sessionFor("demo", getDb("demo")), NO_STORE);
  }

  const kind = kindFromToken(req.token);
  if (!kind) return fail(401, "unauthorized", "Log in to continue.");
  const db = getDb(kind);

  // ---- auth / meta / consent
  if (path === "/app/auth/me" && method === "GET") return json(200, db.me, PRIVATE);
  if (path === "/app/auth/logout" && method === "POST") {
    if (req.token) {
      liveTokens.delete(req.token);
      deadTokens.add(req.token);
    }
    return noContent();
  }
  if (path === "/app/meta" && method === "GET") {
    const meta: AppMeta = {
      profile_version: db.profileVersion,
      updated_at: db.updatedAt,
      app_version: "0.1.0-mock",
      ai_provider: AI_PROVIDER,
      consent_version: CONSENT_VERSION,
      limits: {
        resume_upload_max_bytes: 5242880,
        linkedin_zip_max_bytes: 10485760,
        braindump_max_chars: 20000,
        resumes_per_day: 20,
      },
    };
    return json(200, meta);
  }
  if (path === "/app/consent" && method === "POST") {
    if (!isObject(body) || body.version !== CONSENT_VERSION) {
      return validation("version", `Consent must be to the current notice (${CONSENT_VERSION}).`);
    }
    db.me = { ...db.me, consent: { version: CONSENT_VERSION, consent_at: now() }, consent_current: true };
    return json(200, db.me.consent);
  }

  // ---- imports
  if (path.startsWith("/app/imports/") && method === "POST") {
    if (!db.me.consent_current) {
      return fail(428, "consent_required", "Read and accept the data notice before your first upload.", {
        consent_version: CONSENT_VERSION,
      });
    }
    const what = path.slice("/app/imports/".length);
    if (what === "resume") {
      const file = fileFrom(req.form);
      if (!file) return validation("file", "Choose a PDF or DOCX file.");
      if (file.size > 5242880) return fail(413, "file_too_large", "That file is over 5 MB.");
      const name = file.name.toLowerCase();
      const k: ImportKind | null = name.endsWith(".pdf") ? "pdf" : name.endsWith(".docx") ? "docx" : null;
      if (!k) return fail(415, "unsupported_media_type", "Upload a PDF or DOCX file.");
      return json(201, runImport(db, k, file.name));
    }
    if (what === "linkedin") {
      const file = fileFrom(req.form);
      if (!file) return validation("file", "Choose your LinkedIn export ZIP.");
      if (file.size > 10485760) return fail(413, "file_too_large", "That file is over 10 MB.");
      if (!file.name.toLowerCase().endsWith(".zip")) return fail(415, "unsupported_media_type", "Upload the ZIP file LinkedIn sent you.");
      return json(201, runImport(db, "linkedin", file.name));
    }
    if (what === "github") {
      if (!isObject(body) || typeof body.username !== "string" || !/^[A-Za-z0-9](-?[A-Za-z0-9]){0,38}$/.test(body.username)) {
        return validation("username", "A GitHub username is 1 to 39 letters, digits or single hyphens.");
      }
      return json(201, runImport(db, "github", "GitHub public repositories"));
    }
    if (what === "braindump") {
      if (!isObject(body) || typeof body.text !== "string" || body.text.trim().length < 1) {
        return validation("text", "Paste or type some notes first.");
      }
      if (body.text.length > 20000) return validation("text", "Keep it under 20,000 characters.");
      return json(201, runImport(db, "braindump", "Brain dump"));
    }
  }
  if (path === "/app/sources" && method === "GET") return json(200, { data: db.sources }, PRIVATE);

  // ---- facts
  if (path === "/app/facts" && method === "GET") {
    const q = req.query ?? {};
    let list = db.facts.filter((f) => (q.status ? f.status === q.status : f.status !== "rejected"));
    if (q.type) list = list.filter((f) => f.type === q.type);
    if (q.q) {
      const needle = q.q.toLowerCase();
      list = list.filter((f) =>
        [f.text, f.organization ?? "", f.title ?? "", ...f.skills].some((s) => s.toLowerCase().includes(needle)),
      );
    }
    return json(200, { profile_version: db.profileVersion, data: sortFacts(list) }, PRIVATE);
  }
  if (path === "/app/facts" && method === "POST") {
    if (!isObject(body) || typeof body.type !== "string" || typeof body.text !== "string") {
      return validation("text", "Choose a type and write the fact.");
    }
    const b = body as FactCreate;
    const bad = unknownKey(body, FACT_CREATE_KEYS) ?? checkFactFields(b);
    if (bad) return bad;
    const fact: Fact = {
      id: rid("fact"),
      type: b.type,
      text: b.text.trim(),
      organization: b.organization ?? null,
      title: b.title ?? null,
      start_date: b.start_date ?? null,
      end_date: b.end_date ?? null,
      metrics: b.metrics ?? [],
      skills: b.skills ?? [],
      evidence: { source: "manual", quote: b.evidence_quote?.trim() || "entered by candidate", stated_on: null },
      status: "unverified",
      confidence: 1,
      visibility: b.visibility ?? "resume",
      source_id: null,
      created_at: now(),
      verified_at: null,
    };
    db.facts.push(fact);
    return json(201, fact);
  }
  const factMatch = /^\/app\/facts\/([^/]+)(?:\/(verify|reject|restore))?$/.exec(path);
  if (factMatch) {
    const id = decodeURIComponent(factMatch[1]);
    const action = factMatch[2];
    const fact = db.facts.find((f) => f.id === id);
    if (!fact) return fail(404, "not_found", "No fact with that id.");
    if (!action && method === "PATCH") {
      if (!isObject(body) || Object.keys(body).length === 0) return validation("body", "Send at least one field to change.");
      if ("status" in body) return validation("status", "Use verify, reject or restore to change the status.");
      const b = body as FactUpdate;
      const bad = unknownKey(body, FACT_UPDATE_KEYS) ?? checkFactFields(b);
      if (bad) return bad;
      for (const k of FACT_UPDATE_KEYS) {
        if (k in b) (fact as Record<string, unknown>)[k] = (b as Record<string, unknown>)[k];
      }
      if (fact.status === "verified") bump(db);
      return json(200, fact);
    }
    if (action && method === "POST") {
      if (action === "verify") {
        if (fact.status === "rejected") {
          return fail(409, "invalid_transition", "Restore this fact before verifying it.");
        }
        if (fact.status === "unverified") {
          fact.status = "verified";
          fact.verified_at = now();
          bump(db);
          // An interview rewrite replaces the old fact only once the candidate verifies it.
          const old = fact.replaces_fact_id ? db.facts.find((f) => f.id === fact.replaces_fact_id) : undefined;
          if (old && old.status !== "rejected") {
            old.status = "rejected";
            old.verified_at = null;
          }
        }
        return json(200, fact);
      }
      if (action === "reject") {
        if (fact.status === "verified") bump(db);
        fact.status = "rejected";
        fact.verified_at = null;
        return json(200, fact);
      }
      if (action === "restore") {
        if (fact.status !== "rejected") return fail(409, "invalid_transition", "Only a rejected fact can be restored.");
        fact.status = "unverified";
        return json(200, fact);
      }
    }
  }

  // ---- contact and answers
  if (path === "/app/contact" && method === "GET") {
    return json(200, { contact: db.contact, updated_at: db.contactUpdatedAt }, NO_STORE);
  }
  if (path === "/app/contact" && method === "PUT") {
    if (!isObject(body) || typeof body.name !== "string" || !body.name.trim()) return validation("name", "Enter your name.");
    const extra = unknownKey(body, new Set(CONTACT_KEYS));
    if (extra) return extra;
    for (const k of CONTACT_KEYS) {
      if (!(k in body)) return validation(k, "Send every contact field; use null for an empty one.");
      if (k !== "name" && body[k] !== null && typeof body[k] !== "string") return validation(k, "Use text or null.");
    }
    if (typeof body.email === "string" && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(body.email)) {
      return validation("email", "Enter a valid email address.");
    }
    for (const k of ["linkedin_url", "github_url", "portfolio_url"] as const) {
      const v = body[k];
      if (typeof v === "string" && !/^https?:\/\/\S+$/i.test(v)) return validation(k, "Enter a full link starting with https://.");
    }
    db.contact = body as Contact;
    db.contactUpdatedAt = now();
    return json(200, { contact: db.contact, updated_at: db.contactUpdatedAt }, NO_STORE);
  }
  if (path === "/app/answers" && method === "GET") return json(200, db.answers, NO_STORE);
  if (path === "/app/answers" && method === "PUT") {
    if (!isObject(body)) return validation("body", "Send every answer.");
    const n = body.notice_period_days;
    if (n !== null && (typeof n !== "number" || !Number.isInteger(n) || n < 0 || n > 180)) {
      return validation("notice_period_days", "Notice period is 0 to 180 days.");
    }
    for (const f of ["current_ctc_lpa", "expected_ctc_lpa"] as const) {
      const v = body[f];
      if (v !== null && (typeof v !== "number" || v < 0)) return validation(f, "Enter a number of lakhs per annum, or leave it empty.");
    }
    db.answers = { ...(body as Omit<Answers, "updated_at">), updated_at: now() } as Answers;
    return json(200, db.answers, NO_STORE);
  }

  // ---- keys
  if (path === "/app/keys" && method === "GET") {
    const data = [...db.keys].sort((a, b) => b.created_at.localeCompare(a.created_at));
    return json(200, { data });
  }
  if (path === "/app/keys" && method === "POST") {
    if (!isObject(body) || typeof body.name !== "string" || !body.name.trim() || body.name.length > 100) {
      return validation("name", "Give the key a name (up to 100 characters).");
    }
    const scopes = Array.isArray(body.scopes) ? (body.scopes as ApiScope[]) : [];
    if (scopes.length === 0 || scopes.some((s) => !SCOPES.includes(s)) || new Set(scopes).size !== scopes.length) {
      return validation("scopes", "Choose at least one scope.");
    }
    const key = randomKey();
    const row: ApiKey = {
      id: rid("key"),
      name: body.name.trim(),
      prefix: key.slice(0, 12),
      scopes,
      created_at: now(),
      last_used_at: null,
      revoked_at: null,
    };
    db.keys.push(row);
    const created: ApiKeyCreated = { ...row, key };
    return json(201, created, NO_STORE);
  }
  const keyMatch = /^\/app\/keys\/([^/]+)$/.exec(path);
  if (keyMatch && method === "DELETE") {
    const key = db.keys.find((k) => k.id === decodeURIComponent(keyMatch[1]));
    if (!key) return fail(404, "not_found", "No key with that id.");
    if (!key.revoked_at) key.revoked_at = now();
    return noContent();
  }

  // ---- suggestions
  if (path === "/app/suggestions" && method === "GET") {
    const status = req.query?.status ?? "pending";
    const data = db.suggestions
      .filter((s) => s.status === status)
      .sort((a, b) => b.created_at.localeCompare(a.created_at));
    return json(200, { data }, PRIVATE);
  }
  const sugMatch = /^\/app\/suggestions\/([^/]+)\/(accept|reject)$/.exec(path);
  if (sugMatch && method === "POST") {
    const sug = db.suggestions.find((s) => s.id === decodeURIComponent(sugMatch[1]));
    if (!sug) return fail(404, "not_found", "No suggestion with that id.");
    if (sug.status !== "pending") return fail(409, "already_decided", "This suggestion was already decided.");
    if (sugMatch[2] === "reject") {
      sug.status = "rejected";
      return json(200, { suggestion: sug, fact: null });
    }
    if (!isObject(body) || typeof body.evidence !== "string" || !body.evidence.trim() || body.evidence.length > 1000) {
      return validation("evidence", "Say in your own words what backs this (up to 1,000 characters).");
    }
    const extraKey = unknownKey(body, new Set(["evidence", "skills", "metrics"]));
    if (extraKey) return extraKey;
    // The candidate may drop suggested skills and numbers, never add or change one.
    const suggestedSkills = sug.fact.skills ?? [];
    let skills = suggestedSkills;
    if (body.skills !== undefined) {
      if (!Array.isArray(body.skills) || body.skills.some((x) => typeof x !== "string")) {
        return validation("skills", "Skills are a list of names.");
      }
      const allowed = new Set(suggestedSkills.map((x) => x.toLowerCase()));
      const added = (body.skills as string[]).find((x) => !allowed.has(x.toLowerCase()));
      if (added) return validation("skills", `"${added}" was not in the suggestion; add it to the fact yourself if it is true.`);
      skills = body.skills as string[];
    }
    const suggestedMetrics = sug.fact.metrics ?? [];
    let metrics = suggestedMetrics;
    if (body.metrics !== undefined) {
      if (!Array.isArray(body.metrics) || !body.metrics.every(isMetric)) {
        return validation("metrics", "Each number needs a numeric value and a unit.");
      }
      const changed = body.metrics.find((m) => !suggestedMetrics.some((x) => x.value === m.value && x.unit === m.unit));
      if (changed) return validation("metrics", "Only the suggested numbers can be kept.");
      metrics = body.metrics;
    }
    const at = now();
    const fact: Fact = {
      id: rid("fact"),
      type: sug.fact.type,
      text: sug.fact.text,
      organization: sug.fact.organization ?? null,
      title: sug.fact.title ?? null,
      start_date: sug.fact.start_date ?? null,
      end_date: sug.fact.end_date ?? null,
      metrics: clone(metrics),
      skills: [...skills],
      evidence: { source: "suggestion", quote: body.evidence.trim(), stated_on: at.slice(0, 10) },
      status: "verified",
      confidence: 1,
      visibility: "resume",
      source_id: null,
      created_at: at,
      verified_at: at,
    };
    db.facts.push(fact);
    sug.status = "accepted";
    bump(db);
    return json(200, { suggestion: sug, fact });
  }

  // ---- export and delete
  if (path === "/app/export" && method === "GET") {
    const format = req.query?.format;
    if (format !== "json_resume" && format !== "raw") return validation("format", "Use json_resume or raw.");
    const day = now().slice(0, 10);
    const body = format === "raw" ? exportRaw(db) : exportJsonResume(db);
    return json(200, body, {
      ...NO_STORE,
      "Content-Disposition": `attachment; filename="proofcv-export-${format === "raw" ? "raw" : "json-resume"}-${day}.json"`,
    });
  }
  if (path === "/app/account" && method === "DELETE") {
    if (!isObject(body) || body.confirm !== "DELETE MY DATA") {
      return validation("confirm", 'Type "DELETE MY DATA" exactly to confirm.');
    }
    delete dbs[kind];
    for (const [t, k] of liveTokens) {
      if (k === kind) {
        liveTokens.delete(t);
        deadTokens.add(t);
      }
    }
    if (req.token) deadTokens.add(req.token);
    return noContent();
  }

  // ---- interview
  const wave3 = interviewRoutes(req, db) ?? jobAndResumeRoutes(req, db);
  if (wave3) return wave3;

  return fail(404, "not_found", "This is not available in demo mode yet.");
}

// ---------------------------------------------------------------- wave 3: interview

function interviewRoutes(req: ApiRequest, db: Db): ApiResponse | null {
  const { method, path } = req;
  const body = req.json;
  if (path === "/app/interview/sessions" && method === "POST") {
    let requested: string[] | undefined;
    if (body !== undefined && body !== null) {
      if (!isObject(body)) return validation("body", "Send an object, or no body.");
      const extra = unknownKey(body, new Set(["fact_ids"]));
      if (extra) return extra;
      const ids = body.fact_ids;
      if (ids !== undefined) {
        if (!Array.isArray(ids) || ids.length < 1 || ids.length > 5 || ids.some((x) => typeof x !== "string") || new Set(ids).size !== ids.length) {
          return validation("fact_ids", "Choose 1 to 5 different bullets.");
        }
        requested = ids as string[];
      }
    }
    const pick = chooseQueue(db.facts, requested);
    if (!pick.ok) return fail(404, "not_found", `No verified fact with id ${pick.missing}.`);
    const id = rid("ivs");
    const s = startInterview(id, now(), AI_PROVIDER, pick.ids);
    db.interviews[id] = s;
    return json(201, { session_id: id, turn: firstTurn(s) });
  }
  const m = /^\/app\/interview\/sessions\/([^/]+)\/(answer|proposals\/([^/]+)\/(accept|reject))$/.exec(path);
  if (!m || method !== "POST") return null;
  const s = db.interviews[decodeURIComponent(m[1])];
  if (!s) return fail(404, "not_found", "No interview with that id.");
  if (m[2] === "answer") {
    if (s.finished) return fail(409, "session_finished", "This interview is finished; start a new one.");
    if (!isObject(body)) return validation("body", "Send text, dont_know or skip.");
    const keys = Object.keys(body);
    if (keys.length !== 1) return validation("body", "Send exactly one of text, dont_know or skip.");
    if (keys[0] === "text") {
      if (typeof body.text !== "string" || body.text.length < 1 || body.text.length > 5000) {
        return validation("text", "Write between 1 and 5,000 characters.");
      }
      if (!body.text.trim()) return validation("text", "Write an answer, or choose I don't know.");
    } else if (!((keys[0] === "dont_know" || keys[0] === "skip") && body[keys[0]] === true)) {
      return validation("body", "Send exactly one of text, dont_know or skip.");
    }
    return json(200, answerTurn(s, body as InterviewAnswer, db.facts));
  }
  const n = Number(m[3]);
  const p = Number.isInteger(n) ? s.proposals.find((x) => x.n === n) : undefined;
  if (!p) return fail(404, "not_found", "No proposal with that number.");
  if (p.status !== "pending") return fail(409, "already_decided", "This proposal was already decided.");
  if (m[4] === "reject") {
    p.status = "rejected";
    return json(200, { proposal: publicProposal(p), fact: null });
  }
  const base = db.facts.find((f) => f.id === (p.replaces_fact_id ?? p.target));
  const at = now();
  const fact: Fact = {
    id: rid("fact"),
    type: base?.type ?? "bullet",
    text: p.text,
    organization: base?.organization ?? null,
    title: base?.title ?? null,
    start_date: base?.start_date ?? null,
    end_date: base?.end_date ?? null,
    metrics: clone(p.metrics),
    skills: [...p.skills],
    evidence: { source: "interview", quote: `stated in interview on ${at.slice(0, 10)}`, stated_on: at.slice(0, 10) },
    status: "unverified",
    confidence: 1,
    visibility: "resume",
    source_id: null,
    replaces_fact_id: p.replaces_fact_id,
    created_at: at,
    verified_at: null,
  };
  db.facts.push(fact);
  p.status = "accepted";
  return json(201, { proposal: publicProposal(p), fact });
}

// ---------------------------------------------------------------- wave 3: jobs and resumes

function resumeItem(r: Resume) {
  return {
    id: r.id,
    profile_version: r.profile_version,
    job_ref: r.job_ref,
    audience: r.audience,
    template: r.template,
    page_count: r.page_count,
    created_at: r.created_at,
  };
}

function resumeId(): string {
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return "res_" + Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

function jobAndResumeRoutes(req: ApiRequest, db: Db): ApiResponse | null {
  const { method, path } = req;
  const body = req.json;
  if (path === "/app/jobs" && method === "GET") {
    const cursor = req.query?.cursor;
    const open = JOBS.filter((j) => j.status === "open");
    let from = 0;
    if (cursor !== undefined) {
      const c = /^c(\d+)$/.exec(cursor);
      if (!c) return validation("cursor", "Use the next_cursor from the previous page.");
      from = Number(c[1]);
    }
    const data = open.slice(from, from + JOBS_PAGE);
    const next = from + JOBS_PAGE < open.length ? `c${from + JOBS_PAGE}` : null;
    return json(200, { data, next_cursor: next });
  }
  const jobMatch = /^\/app\/jobs\/([^/]+)$/.exec(path);
  if (jobMatch && method === "GET") {
    const id = decodeURIComponent(jobMatch[1]);
    const job = JOBS.find((j) => j.id === id);
    if (!job) return fail(404, "job_not_found", `JobPulse has no job with id ${id}.`);
    return json(200, job);
  }
  if (path === "/app/resumes" && method === "GET") {
    // Newest first; resumes made in the same second keep the order they were made in.
    const data = [...db.resumes].reverse().sort((a, b) => b.created_at.localeCompare(a.created_at)).map(resumeItem);
    return json(200, { data }, PRIVATE);
  }
  if (path === "/app/resumes" && method === "POST") return createResume(db, body);
  const resMatch = /^\/app\/resumes\/([^/]+?)(\/pdf)?$/.exec(path);
  if (resMatch && method === "GET") {
    const r = db.resumes.find((x) => x.id === decodeURIComponent(resMatch[1]));
    if (!r) return fail(404, "not_found", "No resume with that id.");
    if (!resMatch[2]) return json(200, r, { ...PRIVATE, ETag: `"${r.id}-v1"` });
    const bytes = buildPdf(resumeLinesForPdf(r, db.contact, db.facts));
    return {
      status: 200,
      headers: new Headers({
        "Content-Type": "application/pdf",
        ...PRIVATE,
        ETag: `"${r.id}-pdf-c${db.contactUpdatedAt ? Date.parse(db.contactUpdatedAt) % 1000 : 0}-t1"`,
        "Content-Disposition": `attachment; filename="resume-${r.id}.pdf"`,
      }),
      body: new Blob([bytes.slice().buffer], { type: "application/pdf" }),
    };
  }
  return null;
}

function createResume(db: Db, body: unknown): ApiResponse {
  if (!isObject(body)) return validation("body", "Give a job and an audience.");
  const extra = unknownKey(body, new Set(["job_id", "job_description", "audience", "max_pages"]));
  if (extra) return extra;
  const hasId = body.job_id !== undefined;
  const hasText = body.job_description !== undefined;
  if (hasId === hasText) {
    return fail(422, "validation_error", "Give exactly one of job_id or job_description.", {
      fields: [{ field: "body", message: "job_id and job_description are mutually exclusive." }],
    });
  }
  if (!["startup", "gcc", "mnc", "government"].includes(body.audience as string)) {
    return validation("audience", "Choose startup, gcc, mnc or government.");
  }
  const maxPages = body.max_pages ?? 2;
  if (maxPages !== 1 && maxPages !== 2) return validation("max_pages", "Use 1 or 2.");
  let job: Parameters<typeof tailor>[0]["job"];
  if (hasId) {
    if (typeof body.job_id !== "string" || !/^jp_[a-z0-9]+(-[a-z0-9]+)*$/.test(body.job_id)) {
      return validation("job_id", "A JobPulse job id looks like jp_backend-engineer.");
    }
    const j = JOBS.find((x) => x.id === body.job_id);
    if (!j) return fail(404, "job_not_found", `JobPulse has no job with id ${body.job_id}.`);
    if (j.status === "closed") return fail(409, "job_closed", `JobPulse job ${j.id} is closed; no resume was created.`);
    if (j.status === "expired") return fail(422, "job_expired", `JobPulse job ${j.id} has expired; no resume was created.`);
    job = {
      ref: { source: "jobpulse", job_id: j.id, title: j.title, company_name: j.company.name, description_sha256: sha256Hex(j.description) },
      text: `${j.title}\n${j.description}`,
      keywords: jobKeywords(j),
    };
  } else {
    const text = body.job_description;
    if (typeof text !== "string" || text.trim().length < 50 || text.length > 20000) {
      return validation("job_description", "Paste the job description: 50 to 20,000 characters.");
    }
    const first = text.trim().split("\n")[0].trim();
    job = {
      ref: {
        source: "pasted",
        job_id: null,
        title: first.length <= 80 ? first.replace(/[.:]$/, "") : null,
        company_name: null,
        description_sha256: sha256Hex(text),
      },
      text,
      keywords: keywordsIn(text, Array.from(new Set(db.facts.flatMap((f) => f.skills)))),
    };
  }
  const day = now().slice(0, 10);
  if (db.resumesToday.day !== day) db.resumesToday = { day, n: 0 };
  if (db.resumesToday.n >= RESUMES_PER_DAY) {
    const wait = Math.max(1, Math.ceil((Date.parse(`${day}T00:00:00Z`) + 86400_000 - Date.now()) / 1000));
    return json(
      429,
      { error: "daily_resume_limit", message: `Limit of ${RESUMES_PER_DAY} new resumes per day reached.`, retry_after_seconds: wait },
      { "Retry-After": String(wait) },
    );
  }
  db.resumesToday.n += 1; // counted once tailoring starts, as on the server
  const out = tailor({
    id: resumeId(),
    at: now(),
    profileVersion: db.profileVersion,
    provider: AI_PROVIDER,
    facts: db.facts,
    audience: body.audience as Resume["audience"],
    maxPages: maxPages as 1 | 2,
    job,
  });
  if (!out.ok) return fail(422, "honesty_check_failed", out.message, { honesty_report: out.report });
  db.resumes.push(out.resume);
  return json(201, out.resume, { Location: `/app/resumes/${out.resume.id}`, ETag: `"${out.resume.id}-v1"` });
}

/** Same signature as the real transport; adds a short delay so loading states are visible. */
export async function mockTransport(req: ApiRequest): Promise<ApiResponse> {
  const slow = req.method === "POST" && (req.path === "/app/resumes" || req.path.startsWith("/app/interview/"));
  // No delay outside the browser (node --test drives this module directly).
  if (typeof window !== "undefined") await new Promise((r) => setTimeout(r, slow ? 600 : 120));
  // Return copies so callers cannot mutate the fake database by accident (a PDF Blob is immutable already).
  const res = handle(req);
  const body = res.body === null || res.body instanceof Blob ? res.body : clone(res.body);
  return { ...res, body };
}
