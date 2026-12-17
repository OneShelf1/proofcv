/**
 * MOCK-mode tailoring. A scripted stand-in for the server's tailor + honesty pipeline, used only in demo mode.
 * It follows the real rules: lines come only from verified, resume-visible facts and cite them; code checks
 * (citations, numbers, skills) and a scripted judge drop anything else; keyword coverage and gaps are worked
 * out from the verified skills, never from the draft. The draft deliberately contains one inflated line
 * ("Led a team of 4 ...") so the demo shows a dropped bullet. All data is the fictional dev4y_rahul candidate.
 */
import type { AppMeta, Bullet, CodeCheck, DroppedBullet, Fact, Gap, HonestyReport, Job, JudgeVerdict, Resume, Section } from "../types";
import { mentionsSkill, numbersIn } from "../../facts";

export type TailorInput = {
  id: string;
  at: string;
  profileVersion: number;
  provider: AppMeta["ai_provider"];
  facts: Fact[];
  audience: Resume["audience"];
  maxPages: 1 | 2;
  job: { ref: Resume["job_ref"]; text: string; keywords: string[] };
};

export type TailorOutcome = { ok: true; resume: Resume } | { ok: false; report: HonestyReport; message: string };

type Draft = {
  section: string;
  text: string;
  fact_ids: string[];
  judge?: Omit<JudgeVerdict, "bullet_index">;
  /** The planted inflated line: kept in the draft next to its honest version whatever the page limit. */
  planted?: boolean;
};

const COMMON_SKILLS = [
  "Go", "Java", "Python", "JavaScript", "TypeScript", "Node.js", "React", "SQL", "PostgreSQL", "MySQL", "Redis",
  "Kafka", "Kubernetes", "Docker", "AWS", "Azure", "GCP", "Terraform", "Linux", "Git", "CI/CD", "gRPC",
  "REST APIs", "Microservices", "Spring Boot", "MongoDB", "Jenkins",
];

/** Job keywords found in a pasted description: known skill names only ("Go" must be written as Go). */
export function keywordsIn(text: string, extra: string[]): string[] {
  const out: string[] = [];
  for (const k of [...COMMON_SKILLS, ...extra]) {
    const hit = k === "Go" ? /\bGo(lang)?\b/.test(text) : mentionsSkill(text, k);
    if (hit && !out.some((o) => o.toLowerCase() === k.toLowerCase() || mentionsSkill(o, k))) out.push(k);
  }
  return out;
}

function sameSkill(a: string, b: string): boolean {
  return a.toLowerCase() === b.toLowerCase() || mentionsSkill(a, b) || mentionsSkill(b, a);
}

/** Hand-written rephrasings of the demo candidate's verified facts: shorter, same verbs, same numbers. */
const REPHRASED: { ids: string[]; text: string }[] = [
  {
    ids: ["fact_f97", "fact_f98"],
    text: "Added a Redis cache for status lookups and found a missing index on txn_ref; p95 latency of the payment status API came down from 800 ms to 300 ms.",
  },
  {
    ids: ["fact_f99", "fact_f100"],
    text: "Helped build the payout reconciliation service; wrote the bank settlement file parsers for 3 banks and the mismatch report job.",
  },
  { ids: ["fact_f102"], text: "Review pull requests for 2 junior engineers." },
  { ids: ["fact_f103"], text: "On call 1 week every month." },
  {
    ids: ["fact_f109", "fact_f110"],
    text: "In a team of 4, broke an insurance client's policy admin monolith into Spring Boot services; built 2 of them (policy lookup and premium calculation).",
  },
  { ids: ["fact_f113"], text: "Wrote JUnit tests for own services and tested manually with Postman before releases." },
];

/** The planted inflation: a stronger verb and a team size the fact never states. Always dropped. */
const INFLATED = {
  after: "fact_f99",
  text: "Led a team of 4 to build the payout reconciliation service.",
  fact_ids: ["fact_f99"],
};

function yearsOfExperience(facts: Fact[], at: string): number {
  const starts = facts.filter((f) => f.type === "role" && f.status === "verified" && f.start_date).map((f) => f.start_date as string);
  if (starts.length === 0) return 0;
  const first = starts.sort()[0];
  const [y, m] = first.split("-").map(Number);
  const [ny, nm] = at.slice(0, 7).split("-").map(Number);
  return (ny - y) + (nm - m) / 12;
}

function codeChecks(index: number, d: Draft, byId: Map<string, Fact>, verifiedSkills: string[]): CodeCheck[] {
  const out: CodeCheck[] = [];
  if (d.fact_ids.length === 0) {
    out.push({ bullet_index: index, rule: "missing_fact_ids", detail: "The line cites no fact." });
    return out;
  }
  const cited = d.fact_ids.map((id) => byId.get(id));
  d.fact_ids.forEach((id, i) => {
    const f = cited[i];
    if (!f || f.status !== "verified") out.push({ bullet_index: index, rule: "unverified_fact", detail: `${id} is not a verified fact.` });
  });
  const known = new Set<number>();
  for (const f of cited) {
    if (!f) continue;
    for (const n of numbersIn(f.text)) known.add(n);
    for (const m of f.metrics) known.add(m.value);
  }
  for (const n of new Set(numbersIn(d.text))) {
    if (!known.has(n)) {
      out.push({ bullet_index: index, rule: "number_not_in_facts", detail: `${n} does not appear in ${d.fact_ids.join(", ")}.` });
    }
  }
  for (const k of keywordsIn(d.text, [])) {
    if (!verifiedSkills.some((v) => sameSkill(v, k))) {
      out.push({ bullet_index: index, rule: "skill_not_verified", detail: `${k} is not a verified skill.` });
    }
  }
  return out;
}

export function tailor(input: TailorInput): TailorOutcome {
  const { facts, provider, job, audience } = input;
  const ai = provider !== "none";
  const byId = new Map(facts.map((f) => [f.id, f]));
  const ok = facts.filter((f) => f.status === "verified" && f.visibility === "resume");
  const verifiedSkills = Array.from(new Set(ok.flatMap((f) => f.skills)));
  const jobSkill = (s: string) => job.keywords.some((k) => sameSkill(k, s));
  const roleStart = (org: string | null) =>
    ok.filter((f) => f.type === "role" && f.organization === org).map((f) => f.start_date ?? "").sort().pop() ?? "";

  // ---- skills line: verified skill facts, the job's first
  const skillFacts: Fact[] = [];
  for (const f of ok.filter((x) => x.type === "skill")) {
    if (!skillFacts.some((s) => s.text.toLowerCase() === f.text.toLowerCase())) skillFacts.push(f);
  }
  skillFacts.sort((a, b) => Number(jobSkill(b.text)) - Number(jobSkill(a.text)));
  const limitSkills = skillFacts.slice(0, input.maxPages === 1 ? 8 : 12);

  // ---- experience lines
  const bullets = ok.filter((f) => f.type === "bullet" && f.organization);
  const used = new Set<string>();
  const experience: Draft[] = [];
  if (ai) {
    for (const r of REPHRASED) {
      if (r.ids.every((id) => bullets.some((b) => b.id === id))) {
        experience.push({ section: "Experience", text: r.text, fact_ids: r.ids, judge: { supported: true, issue: "none", explanation: "Same verbs and numbers as the cited facts." } });
        r.ids.forEach((id) => used.add(id));
        if (r.ids.includes(INFLATED.after)) {
          experience.push({
            section: "Experience",
            text: INFLATED.text,
            fact_ids: INFLATED.fact_ids,
            planted: true,
            judge: {
              supported: false,
              issue: "stronger_verb",
              explanation: `"Led a team of 4" claims more than fact_f99, which says "helped build" and that the lead, Arjun, led it.`,
            },
          });
        }
      }
    }
  }
  for (const b of bullets) {
    if (used.has(b.id)) continue;
    experience.push({ section: "Experience", text: b.text, fact_ids: [b.id], judge: { supported: true, issue: "none", explanation: "The fact as the candidate wrote it." } });
  }
  experience.sort((a, b) => {
    const oa = byId.get(a.fact_ids[0])?.organization ?? null;
    const ob = byId.get(b.fact_ids[0])?.organization ?? null;
    return roleStart(ob).localeCompare(roleStart(oa));
  });
  const relevance = (d: Draft) => d.fact_ids.flatMap((id) => byId.get(id)?.skills ?? []).filter(jobSkill).length;
  const cap = input.maxPages === 1 ? 5 : 9;
  const chosen = new Set(
    experience
      .map((d, i) => ({ d, i, r: relevance(d) }))
      .filter((x) => !x.d.planted)
      .sort((a, b) => b.r - a.r || a.i - b.i)
      .slice(0, cap)
      .map((x) => x.i),
  );
  const keptExperience = experience.filter((d, i) => chosen.has(i) || (d.planted && chosen.has(i - 1)));

  const simple = (type: Fact["type"], section: string, max: number): Draft[] =>
    ok
      .filter((f) => f.type === type)
      .slice(0, max)
      .map((f) => ({ section, text: f.text, fact_ids: [f.id], judge: { supported: true, issue: "none" as const, explanation: "Matches the cited fact." } }));

  const skillsDraft: Draft[] = limitSkills.length
    ? [{ section: "Skills", text: limitSkills.map((f) => f.text).join(", "), fact_ids: limitSkills.map((f) => f.id), judge: { supported: true, issue: "none", explanation: "Each skill is a verified skill fact." } }]
    : [];
  const projects = simple("project", "Projects", input.maxPages === 1 ? 2 : 3);
  const education = simple("education", "Education", 2);
  const certs = simple("certification", "Certifications", 3);
  const awards = simple("award", "Achievements", 2);

  // Startups: projects lead. Experienced candidates otherwise: skills, experience, projects, education.
  let draft: Draft[] =
    audience === "startup"
      ? [...skillsDraft, ...projects, ...keptExperience, ...education, ...certs, ...awards]
      : [...skillsDraft, ...keptExperience, ...projects, ...education, ...certs, ...awards];

  // With nothing verified to cite, a model still writes lines from the job; every one of them is dropped.
  if (draft.length === 0 && ai) {
    draft = job.keywords.slice(0, 2).map((k) => ({
      section: "Experience",
      text: `Experienced in ${k} for production systems.`,
      fact_ids: [],
      judge: { supported: false, issue: "unsupported_meaning" as const, explanation: "No verified fact backs this line." },
    }));
  }

  // ---- summary (AI modes only)
  const role = ok
    .filter((f) => f.type === "role" && f.title && !f.end_date)
    .sort((a, b) => (b.start_date ?? "").localeCompare(a.start_date ?? ""))[0];
  let summaryDraft: Draft | null = null;
  if (ai && role && limitSkills.length > 0) {
    const top = limitSkills.slice(0, 4);
    const names = top.map((f) => f.text);
    const list = names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}` : names[0];
    summaryDraft = {
      section: "Summary",
      text: `${role.title}; skills include ${list}.`,
      fact_ids: [role.id, ...top.map((f) => f.id)],
      judge: { supported: true, issue: "none", explanation: "Title and skills match the cited facts." },
    };
  }

  // ---- honesty checks
  const code_checks: CodeCheck[] = [];
  const judge: JudgeVerdict[] = [];
  const dropped: DroppedBullet[] = [];
  const keep = (index: number, d: Draft): boolean => {
    const checks = codeChecks(index, d, byId, verifiedSkills);
    code_checks.push(...checks);
    if (ai && d.judge) judge.push({ bullet_index: index, ...d.judge });
    const judgeFail = ai && d.judge && !d.judge.supported;
    if (checks.length === 0 && !judgeFail) return true;
    const reason = judgeFail
      ? `judge ${d.judge!.issue}: ${d.judge!.explanation}${checks.length ? ` Also: ${checks.map((c) => c.detail).join(" ")}` : ""}`
      : checks.map((c) => `${c.rule}: ${c.detail}`).join(" ");
    dropped.push({ bullet_index: index, text: d.text, fact_ids: d.fact_ids, reason });
    return false;
  };
  const summary: Bullet | null = summaryDraft && keep(-1, summaryDraft) ? { text: summaryDraft.text, fact_ids: summaryDraft.fact_ids } : null;
  const sections: Section[] = [];
  draft.forEach((d, i) => {
    if (!keep(i, d)) return;
    let s = sections.find((x) => x.name === d.section);
    if (!s) {
      s = { name: d.section, bullets: [] };
      sections.push(s);
    }
    s.bullets.push({ text: d.text, fact_ids: d.fact_ids });
  });

  const report: HonestyReport = { passed: sections.length > 0, dropped_bullets: dropped, code_checks, judge, checked_at: input.at };
  if (sections.length === 0) {
    return {
      ok: false,
      report,
      message: draft.length
        ? "Every line failed the honesty checks; no resume was created."
        : "You have no verified facts to build a resume from; no resume was created.",
    };
  }

  // ---- coverage and gaps, from verified skills and the stored resume only
  const onResume = [summary?.text ?? "", ...sections.flatMap((s) => s.bullets.map((b) => b.text))].join("\n");
  const covered: string[] = [];
  const missing: string[] = [];
  const gaps: Gap[] = [];
  for (const k of job.keywords) {
    const held = verifiedSkills.find((v) => sameSkill(v, k));
    if (held && (mentionsSkill(onResume, k) || mentionsSkill(onResume, held))) {
      covered.push(k);
      continue;
    }
    missing.push(k);
    // The most descriptive unverified fact naming it (e.g. "Kubernetes: familiar, not expert ...").
    const waiting = facts
      .filter((f) => f.status === "unverified" && f.skills.some((s) => sameSkill(s, k)))
      .sort((a, b) => b.text.length - a.text.length)[0];
    gaps.push({
      skill: k,
      reason: held
        ? `Verified, but left off this resume to fit ${input.maxPages} page${input.maxPages === 1 ? "" : "s"}.`
        : waiting
          ? `Waiting for you to verify: "${waiting.text}".`
          : `No verified fact mentions ${k}.`,
    });
  }

  const lines = sections.reduce((n, s) => n + s.bullets.length, 0) + (summary ? 1 : 0);
  const under3 = yearsOfExperience(facts, input.at) < 3;
  const pageCount: 1 | 2 = input.maxPages === 2 && !under3 && lines > 18 ? 2 : 1;

  return {
    ok: true,
    resume: {
      id: input.id,
      profile_version: Math.max(1, input.profileVersion),
      job_ref: job.ref,
      audience,
      template: "ats-single-column-v1",
      sections,
      summary,
      honesty_report: report,
      keyword_coverage: { covered, missing },
      gaps,
      page_count: pageCount,
      created_at: input.at,
    },
  };
}

/** Job keywords for a JobPulse job: its must-have skills, then its good-to-have ones. */
export function jobKeywords(j: Job): string[] {
  return [...j.must_have_skills, ...j.nice_to_have_skills];
}
