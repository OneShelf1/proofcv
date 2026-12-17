/** Fact display helpers for the fact bank. Hints are computed by code from the facts themselves. */
import type { Fact, FactStatus, FactType, Metric, Source } from "./api/types";
import { formatDate, formatMonth, formatRange } from "./format";

export const TYPE_LABEL: Record<FactType, string> = {
  role: "Role",
  bullet: "Bullet",
  skill: "Skill",
  education: "Education",
  project: "Project",
  certification: "Certification",
  award: "Award",
  language: "Language",
};

export const STATUS_LABEL: Record<FactStatus, string> = {
  unverified: "To review",
  verified: "Verified",
  rejected: "Rejected",
};

const EVIDENCE_FALLBACK: Record<Fact["evidence"]["source"], string> = {
  resume_pdf: "Old resume (PDF)",
  resume_docx: "Old resume (DOCX)",
  linkedin_export: "LinkedIn data export",
  github: "GitHub public repositories",
  brain_dump: "Brain dump",
  interview: "Interview",
  suggestion: "Suggestion you accepted",
  manual: "Entered by you",
};

export function evidenceLabel(f: Fact, sources: Map<string, Source>): string {
  const ev = f.evidence;
  if (ev.source === "interview") return ev.stated_on ? `Interview, ${formatDate(ev.stated_on)}` : "Interview";
  if (ev.source === "manual") return `Entered by you, ${formatDate(f.created_at)}`;
  if (ev.source === "suggestion") return ev.stated_on ? `Suggestion you accepted, ${formatDate(ev.stated_on)}` : EVIDENCE_FALLBACK.suggestion;
  const src = f.source_id ? sources.get(f.source_id) : undefined;
  if (src?.label) {
    if (src.kind === "linkedin") return `LinkedIn · ${src.label}`;
    if (src.kind === "github") return "GitHub · public repositories";
    return src.label;
  }
  return EVIDENCE_FALLBACK[ev.source];
}

/** The quieter second line under a fact: where and when, from the fact's own fields. */
export function factSubline(f: Fact, all: Fact[]): string {
  const range = f.start_date || f.end_date ? formatRange(f.start_date, f.end_date, f.type === "role") : "";
  if (f.type === "role") return range;
  if (f.type === "skill") {
    const names = new Set(f.skills.map((s) => s.toLowerCase()));
    const used = all.filter(
      (o) => o.type !== "skill" && o.status === "verified" && o.skills.some((s) => names.has(s.toLowerCase())),
    ).length;
    return used > 0 ? `Used in ${used} verified fact${used === 1 ? "" : "s"}` : "";
  }
  if (f.type === "certification") {
    return [f.organization, f.start_date ? formatMonth(f.start_date) : null].filter(Boolean).join(" · ");
  }
  const parts = [f.organization, f.type === "bullet" || f.type === "project" ? f.title : null, range].filter(Boolean);
  if (f.type === "education" && f.title && !f.text.includes(f.title)) parts.splice(1, 0, f.title);
  return Array.from(new Set(parts)).join(" · ");
}

// ------------------------------------------------------------------ skills and numbers behind a fact

/** Lower-case words, keeping + and # so C++ and C# survive. */
function words(s: string): string[] {
  return s
    .toLowerCase()
    .replace(/[^a-z0-9+#]+/g, " ")
    .trim()
    .split(" ")
    .filter(Boolean);
}

/**
 * True when the skill's words appear in the text: "Node.js" matches "nodejs" or "Node JS", "Spring Boot" does
 * not match "Java/Spring". Code heuristic for flagging, never for deciding.
 */
export function mentionsSkill(haystack: string, skill: string): boolean {
  const want = words(skill);
  if (want.length === 0) return true;
  const hay = words(haystack);
  const joined = ` ${hay.join(" ")} `;
  if (joined.includes(` ${want.join(" ")} `)) return true;
  const compact = want.join("");
  for (let i = 0; i < hay.length; i++) {
    let acc = "";
    for (let j = i; j < Math.min(i + 4, hay.length); j++) {
      acc += hay[j];
      if (acc === compact) return true;
    }
  }
  return false;
}

const MULTIPLIER: Record<string, number> = { k: 1e3, lakh: 1e5, lakhs: 1e5, crore: 1e7, crores: 1e7, cr: 1e7, million: 1e6, mn: 1e6 };

/** Every number written in the text, with "20,000", "20k" and "1.2 lakh" read as numbers. */
export function numbersIn(text: string): number[] {
  const out: number[] = [];
  for (const m of text.matchAll(/(\d[\d,]*(?:\.\d+)?)\s*(k|lakhs?|crores?|cr|million|mn)?\b/gi)) {
    const n = Number(m[1].replace(/,/g, ""));
    if (!Number.isFinite(n)) continue;
    out.push(n);
    const mult = m[2] ? MULTIPLIER[m[2].toLowerCase()] : undefined;
    if (mult) out.push(n * mult);
  }
  return out;
}

export function mentionsNumber(haystack: string, value: number): boolean {
  return numbersIn(haystack).some((n) => Math.abs(n - Math.abs(value)) < 1e-9);
}

export type Extra<T> = { item: T; found: boolean };
export type FactExtras = { skills: Extra<string>[]; metrics: Extra<Metric>[] };

/**
 * The structured skills and numbers that verifying a fact also confirms, each marked with whether its words
 * appear in `haystack` (the fact's text and evidence). A skill fact naming only itself is left out.
 */
export function extrasFor(
  f: { type: FactType; text: string; skills?: string[]; metrics?: Metric[] },
  haystack: string,
): FactExtras {
  const self = f.type === "skill" ? words(f.text).join(" ") : null;
  return {
    skills: (f.skills ?? [])
      .filter((s) => words(s).join(" ") !== self)
      .map((s) => ({ item: s, found: mentionsSkill(haystack, s) })),
    metrics: (f.metrics ?? []).map((m) => ({ item: m, found: mentionsNumber(haystack, m.value) })),
  };
}

/** Where a fact's skills and numbers should be found: its own words and the quote it came from. */
export function factHaystack(f: Fact): string {
  return [f.text, f.title ?? "", f.evidence.quote].join("\n");
}

export function factExtras(f: Fact): FactExtras {
  return extrasFor(f, factHaystack(f));
}

export function formatMetric(m: Metric): string {
  return `${m.value.toLocaleString("en-IN")} ${m.unit}`;
}

const VAGUE_START = /^(worked on|work on|involved in|responsible for|helped|handled|took part|testing|code reviews|knowledge of|uses?\b)/i;

/** Why an unverified fact needs a closer look. Code heuristics only; null when nothing stands out. */
export function reviewHint(f: Fact, all: Fact[]): string | null {
  if (f.status !== "unverified") return null;
  const extras = factExtras(f);
  if (extras.skills.some((x) => !x.found) || extras.metrics.some((x) => !x.found)) {
    return "Has a skill or number not in its words: check it";
  }
  const others = all.filter((o) => o.id !== f.id && o.status !== "rejected" && o.type === f.type);
  if (f.type === "role" && f.organization) {
    const clash = others.some(
      (o) =>
        o.organization === f.organization &&
        o.title === f.title &&
        ((f.start_date && o.start_date && o.start_date !== f.start_date) ||
          (f.end_date && o.end_date && o.end_date !== f.end_date)),
    );
    if (clash) return "Dates differ from another source";
  }
  if (f.type === "skill" && f.skills.length > 0) {
    const names = new Set(f.skills.map((s) => s.toLowerCase()));
    const differs = others.some(
      (o) => o.skills.some((s) => names.has(s.toLowerCase())) && o.text.trim().toLowerCase() !== f.text.trim().toLowerCase(),
    );
    if (differs) return "Sources describe this differently";
  }
  if (f.type === "bullet" && f.metrics.length === 0 && (VAGUE_START.test(f.text.trim()) || f.text.split(/\s+/).length < 6)) {
    return "Vague: no scale or result";
  }
  if (f.confidence < 0.6) return "Low confidence: check the wording";
  return null;
}

export function isVague(f: Fact, all: Fact[]): boolean {
  return reviewHint(f, all) === "Vague: no scale or result";
}

/** The headline title: the current verified role with a title, newest first. */
export function currentTitle(facts: Fact[]): string | null {
  const roles = facts
    .filter((f) => f.type === "role" && f.status === "verified" && f.title && !f.end_date)
    .sort((a, b) => (b.start_date ?? "").localeCompare(a.start_date ?? ""));
  return roles[0]?.title ?? null;
}
