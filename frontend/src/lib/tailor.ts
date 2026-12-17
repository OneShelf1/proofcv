/**
 * Pure helpers for the tailor page (no React; unit-tested in tests/tailor.test.mjs). They only arrange what the
 * server returned: the resume's lines, citations, honesty report, coverage and gaps are never computed here.
 */
import type {
  Bullet,
  CodeCheck,
  Fact,
  HonestyReport,
  Job,
  KeywordCoverage,
  Resume,
  ResumeListItem,
  Section,
} from "./api/types";
import { formatRange } from "./format";
import { mentionsSkill, numbersIn } from "./facts";

/** A short, stable label for a fact id chip: "f-97" for "fact_f97", the first 8 hex digits of a UUID. */
export function shortFactId(id: string): string {
  const uuid = /^([0-9a-f]{8})-?[0-9a-f]{4}-?[0-9a-f]{4}/i.exec(id);
  if (uuid) return uuid[1].toLowerCase();
  const seeded = /^fact_([a-z])(\d+)$/i.exec(id);
  if (seeded) return `${seeded[1]}-${seeded[2]}`;
  const bare = id.replace(/^fact_/, "");
  return bare.length > 10 ? `${bare.slice(0, 9)}…` : bare;
}

/** Every line of the stored resume in order: the summary first when there is one. */
export function resumeLines(r: Pick<Resume, "summary" | "sections">): Bullet[] {
  return [...(r.summary ? [r.summary] : []), ...r.sections.flatMap((s) => s.bullets)];
}

/** A cited fact as the chip's tooltip shows it. */
export function citedFactText(f: Fact | undefined): string {
  if (!f) return "This fact is no longer in your profile. The resume keeps the line as it was made.";
  const where = [f.organization, f.title].filter(Boolean).join(", ");
  return where && !f.text.includes(f.organization ?? "\u0000") ? `${f.text} (${where})` : f.text;
}

export type RoleGroup = { key: string; heading: string | null; dates: string; bullets: Bullet[] };

/**
 * Experience lines grouped under their role, in the order the resume lists them. Employer, title and dates come
 * from the verified role facts (code fills them into the PDF the same way); the lines stay exactly as stored.
 */
export function groupByRole(section: Section, factsById: Map<string, Fact>, facts: Fact[]): RoleGroup[] {
  const groups: RoleGroup[] = [];
  for (const b of section.bullets) {
    const cited = b.fact_ids.map((id) => factsById.get(id)).find((f) => f && f.organization);
    const org = cited?.organization ?? null;
    const title = cited?.type === "role" || cited?.type === "bullet" ? cited.title : null;
    const key = `${org ?? ""}|${title ?? ""}`;
    let g = groups.find((x) => x.key === key);
    if (!g) {
      const role = facts.find(
        (f) => f.type === "role" && f.status === "verified" && f.organization === org && (!title || f.title === title),
      );
      g = {
        key,
        heading: org ? [title ?? role?.title, org].filter(Boolean).join(", ") : null,
        dates: role ? formatRange(role.start_date, role.end_date) : "",
        bullets: [],
      };
      groups.push(g);
    }
    g.bullets.push(b);
  }
  return groups;
}

export type CheckLine = { ok: boolean; text: string };

const RULE_TEXT: Record<CodeCheck["rule"], { ok: string; fail: string }> = {
  missing_fact_ids: { ok: "Every line cites a fact", fail: "cited no fact" },
  unverified_fact: { ok: "Every cited fact is verified", fail: "cited a fact you have not verified" },
  number_not_in_facts: { ok: "Every number is in its cited facts", fail: "had a number its facts do not state" },
  skill_not_verified: { ok: "Every skill is a verified skill", fail: "named a skill you have not verified" },
  name_not_in_facts: { ok: "No employer or product outside the cited facts", fail: "named an employer or product not in its facts" },
};

/** The honesty report as a checklist: one line per code rule, then the judge. */
export function honestyChecklist(report: HonestyReport, kept: Bullet[]): CheckLine[] {
  const out: CheckLine[] = [];
  for (const rule of Object.keys(RULE_TEXT) as CodeCheck["rule"][]) {
    const hits = new Set(report.code_checks.filter((c) => c.rule === rule).map((c) => c.bullet_index));
    if (hits.size === 0) {
      let text = RULE_TEXT[rule].ok;
      if (rule === "number_not_in_facts") {
        const nums = Array.from(new Set(kept.flatMap((b) => numbersIn(b.text))));
        if (nums.length > 0) text += ` (${nums.slice(0, 6).map((n) => n.toLocaleString("en-IN")).join(", ")}${nums.length > 6 ? "…" : ""})`;
      }
      out.push({ ok: true, text });
    } else {
      out.push({ ok: false, text: `${hits.size} line${hits.size === 1 ? "" : "s"} ${RULE_TEXT[rule].fail}: dropped` });
    }
  }
  if (report.judge.length === 0) {
    out.push({ ok: true, text: "Judge off: AI is switched off, so lines are your verified facts as written" });
  } else {
    const supported = report.judge.filter((j) => j.supported).length;
    const flagged = report.judge.length - supported;
    out.push({
      ok: flagged === 0,
      text: `Judge: ${supported} line${supported === 1 ? "" : "s"} supported${flagged ? `, ${flagged} flagged and dropped` : ""}`,
    });
  }
  return out;
}

/** Code checks and judge verdicts for one draft line, for the dropped-line details. */
export function findingsFor(report: HonestyReport, index: number): string[] {
  return [
    ...report.code_checks.filter((c) => c.bullet_index === index).map((c) => c.detail),
    ...report.judge.filter((j) => j.bullet_index === index && !j.supported).map((j) => j.explanation),
  ];
}

export type KeywordView = {
  title: string;
  covered: string[];
  missing: string[];
  others: { covered: string[]; missing: string[] } | null;
};

/**
 * Keyword coverage, with the job's must-have skills first when the job is known (a JobPulse job). For a pasted
 * description every keyword the server found is shown together.
 */
export function keywordView(cov: KeywordCoverage, job: Pick<Job, "must_have_skills"> | null): KeywordView {
  const must = job?.must_have_skills ?? [];
  if (must.length === 0) return { title: "Job keywords", covered: cov.covered, missing: cov.missing, others: null };
  const isMust = (k: string) => must.some((m) => m.toLowerCase() === k.toLowerCase() || mentionsSkill(m, k) || mentionsSkill(k, m));
  const covered = cov.covered.filter(isMust);
  const missing = cov.missing.filter(isMust);
  // A must-have the server did not list at all is shown as missing: nothing on the resume backs it.
  for (const m of must) {
    if (![...covered, ...missing].some((k) => k.toLowerCase() === m.toLowerCase() || mentionsSkill(m, k) || mentionsSkill(k, m))) {
      missing.push(m);
    }
  }
  const otherCovered = cov.covered.filter((k) => !isMust(k));
  const otherMissing = cov.missing.filter((k) => !isMust(k));
  return {
    title: "Must-have keywords",
    covered,
    missing,
    others: otherCovered.length + otherMissing.length > 0 ? { covered: otherCovered, missing: otherMissing } : null,
  };
}

/** Version numbers for the resume list, which the server sends newest first: the oldest is version 1. */
export function versionNumbers(list: ResumeListItem[]): Map<string, number> {
  return new Map(list.map((r, i) => [r.id, list.length - i]));
}

export function jobLabel(ref: Resume["job_ref"]): string {
  if (ref.source === "pasted") return ref.title ? `${ref.title} (pasted description)` : "Pasted job description";
  return [ref.title, ref.company_name].filter(Boolean).join(", ") || ref.job_id || "JobPulse job";
}

/** Case-insensitive search over a job's title, company, cities and skills. */
export function matchesJob(job: Job, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  const hay = [
    job.title,
    job.company.name,
    job.company.city,
    job.company.type,
    ...job.location.cities,
    ...job.must_have_skills,
    ...job.nice_to_have_skills,
  ]
    .join(" ")
    .toLowerCase();
  return q.split(/\s+/).every((w) => hay.includes(w));
}
