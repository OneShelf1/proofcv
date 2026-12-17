/**
 * Unit tests for the pure helpers behind the interview and tailor pages: which bullets are vague, the queue and
 * progress shown beside the conversation, the guard on numbers typed into an edited rewrite, and how the
 * tailor page arranges citations, the honesty report and keyword coverage.
 */
import assert from "node:assert/strict";
import { test } from "node:test";
import "./helpers/contract.mjs"; // registers the TypeScript import hooks

const { pickWeakest, weaknesses, buildQueue, progressOf, unbackedNumbers, keepMentioned } = await import("../src/lib/interview.ts");
const { shortFactId, honestyChecklist, keywordView, versionNumbers, groupByRole, citedFactText, matchesJob } = await import(
  "../src/lib/tailor.ts"
);

const fact = (id, text, extra = {}) => ({
  id,
  type: "bullet",
  text,
  organization: "Rupeeline Technologies Pvt Ltd",
  title: "Backend Engineer",
  start_date: null,
  end_date: null,
  metrics: [],
  skills: [],
  evidence: { source: "resume_pdf", quote: text, stated_on: null },
  status: "verified",
  confidence: 0.9,
  visibility: "resume",
  source_id: null,
  created_at: "2026-12-16T05:00:00Z",
  verified_at: "2026-12-16T06:00:00Z",
  ...extra,
});

test("vague bullets: no number, vague verb, no result; only verified resume bullets, weakest first", () => {
  const facts = [
    fact("a", "p95 latency came down from 800ms to 300ms", { metrics: [{ value: 800, unit: "ms" }, { value: 300, unit: "ms" }] }),
    fact("b", "Helped build the payout reconciliation service"),
    fact("c", "Worked on payments"),
    fact("d", "Worked on the refunds module", { status: "unverified" }),
    fact("e", "Worked on internal tools", { visibility: "private" }),
    fact("f", "Java", { type: "skill" }),
  ];
  assert.deepEqual(weaknesses(facts[1]), ["no number", "vague verb", "no result"]);
  assert.deepEqual(weaknesses(facts[0]), []);
  assert.deepEqual(pickWeakest(facts).map((f) => f.id), ["b", "c"], "ties keep profile order");
  assert.equal(pickWeakest(facts, 1).length, 1);
});

test("queue and progress follow the server's targets, adding any it chose that the page did not plan", () => {
  const planned = [fact("a", "A"), fact("b", "B"), fact("c", "C")];
  const lookup = new Map([...planned, fact("x", "X")].map((f) => [f.id, f]));
  let q = buildQueue(planned, ["a", "b"], "b", false, lookup);
  assert.deepEqual(q.map((x) => [x.id, x.state]), [["a", "done"], ["b", "now"], ["c", "next"]]);
  assert.deepEqual(progressOf({ kind: "question", turn_number: 3 }, q), { n: 2, total: 3 });
  q = buildQueue(planned, ["x"], "x", false, lookup);
  assert.deepEqual(q.map((x) => x.id), ["x", "a", "b", "c"]);
  assert.deepEqual(progressOf({ kind: "question", turn_number: 1, progress: { index: 2, total: 5 } }, q), { n: 2, total: 5 }, "the server's index is 1-based");
  q = buildQueue(planned, ["a", "b", "c"], null, true, lookup);
  assert.ok(q.every((x) => x.state === "done"));
});

test("an edited rewrite may not carry a number the candidate never said", () => {
  const said = "I wrote it; it handles roughly 20,000 refunds a day for 3 banks";
  assert.deepEqual(unbackedNumbers("Wrote the job that matches 20k refunds a day for 3 banks", said), []);
  assert.deepEqual(unbackedNumbers("Wrote the job that matches 50,000 refunds a day", said), ["50,000"]);
  assert.deepEqual(unbackedNumbers("Led a team of 10", said), ["10"]);
  const kept = keepMentioned("Wrote the reconciliation job in Go", [{ value: 20000, unit: "refunds per day" }], ["Go", "Kafka"]);
  assert.deepEqual(kept, { metrics: [], skills: ["Go"] });
});

test("fact-id chips: short, stable labels", () => {
  assert.equal(shortFactId("fact_f97"), "f-97");
  assert.equal(shortFactId("3f2a9c1e-4b5d-4e6f-8a7b-9c0d1e2f3a4b"), "3f2a9c1e");
  assert.equal(shortFactId("fact_b_refunds"), "b_refunds");
  assert.match(citedFactText(undefined), /no longer in your profile/);
  assert.equal(citedFactText(fact("a", "Reviews PRs for 2 juniors")), "Reviews PRs for 2 juniors (Rupeeline Technologies Pvt Ltd, Backend Engineer)");
});

test("honesty checklist: one line per code rule and the judge; failures are counted, not hidden", () => {
  const report = {
    passed: true,
    dropped_bullets: [{ bullet_index: 3, text: "Led a team of 4", fact_ids: ["fact_f99"], reason: "judge stronger_verb" }],
    code_checks: [{ bullet_index: 3, rule: "number_not_in_facts", detail: "4 does not appear in fact_f99." }],
    judge: [
      { bullet_index: 0, supported: true, issue: "none", explanation: "ok" },
      { bullet_index: 3, supported: false, issue: "stronger_verb", explanation: "Led > helped" },
    ],
    checked_at: "2026-12-17T09:41:12Z",
  };
  const lines = honestyChecklist(report, [{ text: "From 800 ms to 300 ms", fact_ids: ["fact_f97"] }]);
  assert.equal(lines.length, 6);
  assert.deepEqual(lines.find((l) => /number/.test(l.text)), { ok: false, text: "1 line had a number its facts do not state: dropped" });
  assert.deepEqual(lines.at(-1), { ok: false, text: "Judge: 1 line supported, 1 flagged and dropped" });
  const off = honestyChecklist({ ...report, code_checks: [], judge: [] }, [{ text: "From 800 ms to 300 ms", fact_ids: ["x"] }]);
  assert.match(off.find((l) => /number/.test(l.text)).text, /\(800, 300\)/);
  assert.match(off.at(-1).text, /Judge off/);
});

test("keyword coverage puts the job's must-haves first; a must-have the server did not list counts as missing", () => {
  const view = keywordView(
    { covered: ["Java", "Kafka", "Redis"], missing: ["Kubernetes"] },
    { must_have_skills: ["Java", "Kafka", "Kubernetes", "PostgreSQL"] },
  );
  assert.equal(view.title, "Must-have keywords");
  assert.deepEqual(view.covered, ["Java", "Kafka"]);
  assert.deepEqual(view.missing, ["Kubernetes", "PostgreSQL"]);
  assert.deepEqual(view.others, { covered: ["Redis"], missing: [] });
  assert.equal(keywordView({ covered: ["Go"], missing: [] }, null).title, "Job keywords");
});

test("versions count from the oldest; experience lines group under their verified role", () => {
  const list = [{ id: "res_c" }, { id: "res_b" }, { id: "res_a" }];
  assert.deepEqual([...versionNumbers(list)], [["res_c", 3], ["res_b", 2], ["res_a", 1]]);
  const role = fact("r", "Backend Engineer at Rupeeline", { type: "role", start_date: "2023-10" });
  const b1 = fact("b1", "One");
  const b2 = fact("b2", "Two", { organization: "Nilgiri Infotech Solutions Pvt Ltd", title: "Software Engineer" });
  const byId = new Map([role, b1, b2].map((f) => [f.id, f]));
  const groups = groupByRole(
    { name: "Experience", bullets: [{ text: "One", fact_ids: ["b1"] }, { text: "Two", fact_ids: ["b2"] }] },
    byId,
    [role, b1, b2],
  );
  assert.equal(groups.length, 2);
  assert.equal(groups[0].heading, "Backend Engineer, Rupeeline Technologies Pvt Ltd");
  assert.match(groups[0].dates, /Oct 2023/);
  assert.equal(groups[1].dates, "");
});

test("job search matches title, company, city and skills, every word", () => {
  const job = {
    title: "Senior Backend Engineer",
    company: { name: "Nordhavn Freight", type: "gcc", city: "Bengaluru" },
    location: { cities: ["Bengaluru"], remote: "hybrid" },
    must_have_skills: ["Java", "Kafka"],
    nice_to_have_skills: ["Terraform"],
  };
  assert.ok(matchesJob(job, "java bengaluru"));
  assert.ok(matchesJob(job, ""));
  assert.ok(!matchesJob(job, "java pune"));
});
