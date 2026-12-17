/**
 * Wave 3 mock backend: the interview, JobPulse jobs and tailoring routes, every response checked against
 * contracts/app-openapi.yaml, plus the honesty rules the demo must keep (claude mode; see wave3-none.test.mjs
 * for AI_PROVIDER=none).
 */
import assert from "node:assert/strict";
import { test } from "node:test";
import { caller } from "./helpers/contract.mjs";

const { mockTransport } = await import("../src/lib/api/mock/server.ts");
const { numbersIn } = await import("../src/lib/facts.ts");
const { pickWeakest } = await import("../src/lib/interview.ts");

const creds = { email: "candidate@example.com", password: "a-long-test-password" };

test("interview: one question at a time, proposals only from the candidate's words, accept then verify", async () => {
  const c = caller(mockTransport);
  c.setToken((await c.body("POST", "/app/auth/login", { json: creds, expect: 200 })).token);
  const facts = (await c.body("GET", "/app/facts", { query: { status: "verified" }, expect: 200 })).data;
  const weakest = pickWeakest(facts).map((f) => f.id);
  assert.ok(weakest.length >= 3, "the demo candidate has vague verified bullets to ask about");

  // Bad starts.
  await c.call("POST", "/app/interview/sessions", { json: { fact_ids: ["fact_nope"] }, expect: 404 });
  await c.call("POST", "/app/interview/sessions", { json: { fact_ids: [] }, expect: 422 });
  await c.call("POST", "/app/interview/sessions", { json: { other: 1 }, expect: 422 });

  const started = await c.body("POST", "/app/interview/sessions", { json: { fact_ids: weakest }, expect: 201 });
  const sid = started.session_id;
  assert.equal(started.turn.kind, "question");
  assert.equal(started.turn.target_fact_id, weakest[0]);
  assert.doesNotMatch(started.turn.question, /\d/, "questions never suggest a number");

  // Exactly one of text, dont_know, skip.
  for (const bad of [{ text: "a", skip: true }, { dont_know: false }, { text: "" }, { text: "   " }, {}]) {
    await c.call("POST", `/app/interview/sessions/${sid}/answer`, { json: bad, expect: 422 });
  }

  const a1 = "I wrote the parsers for the bank settlement files and the mismatch report job";
  let turn = await c.body("POST", `/app/interview/sessions/${sid}/answer`, { json: { text: a1 }, expect: 200 });
  assert.equal(turn.kind, "question");
  turn = await c.body("POST", `/app/interview/sessions/${sid}/answer`, { json: { dont_know: true }, expect: 200 });
  assert.equal(turn.kind, "question");
  assert.match(turn.question, /leave the number out/);
  const a3 = "Ops stopped matching the files by hand";
  turn = await c.body("POST", `/app/interview/sessions/${sid}/answer`, { json: { text: a3 }, expect: 200 });
  assert.equal(turn.kind, "proposal");
  const [p] = turn.proposals;
  assert.equal(p.replaces_fact_id, weakest[0]);
  assert.ok([a1, a3].includes(p.evidence_quote), "evidence is the candidate's answer, verbatim");
  assert.deepEqual(p.metrics, [], "no number was given, so none is added");
  for (const n of numbersIn(p.text)) {
    const original = facts.find((f) => f.id === weakest[0]).text;
    assert.ok(numbersIn(p.evidence_quote).includes(n) || numbersIn(original).includes(n), `number ${n} comes from the candidate`);
  }

  const accepted = await c.body("POST", `/app/interview/sessions/${sid}/proposals/${p.n}/accept`, { expect: 201 });
  assert.equal(accepted.fact.status, "unverified", "an accepted proposal still needs the candidate to verify it");
  assert.equal(accepted.fact.evidence.source, "interview");
  assert.match(accepted.fact.evidence.quote, /^stated in interview on \d{4}-\d{2}-\d{2}$/);
  assert.equal(accepted.fact.replaces_fact_id, weakest[0]);
  await c.call("POST", `/app/interview/sessions/${sid}/proposals/${p.n}/accept`, { expect: 409 });
  await c.call("POST", `/app/interview/sessions/${sid}/proposals/99/accept`, { expect: 404 });
  await c.call("POST", `/app/facts/${accepted.fact.id}/verify`, { expect: 200 });
  const rejected = (await c.body("GET", "/app/facts", { query: { status: "rejected" }, expect: 200 })).data;
  assert.ok(rejected.some((f) => f.id === weakest[0]), "verifying the rewrite rejects the bullet it replaces");

  // Next bullet: a number the candidate states is kept, with its unit, and nothing else is added.
  turn = await c.body("POST", `/app/interview/sessions/${sid}/answer`, { json: { skip: true }, expect: 200 });
  assert.equal(turn.kind, "question");
  assert.equal(turn.target_fact_id, weakest[1]);
  await c.body("POST", `/app/interview/sessions/${sid}/answer`, { json: { text: "I added the cache myself" }, expect: 200 });
  await c.body("POST", `/app/interview/sessions/${sid}/answer`, { json: { text: "About 1,200 lookups a minute hit it" }, expect: 200 });
  turn = await c.body("POST", `/app/interview/sessions/${sid}/answer`, { json: { text: "Fewer timeouts" }, expect: 200 });
  assert.equal(turn.kind, "proposal");
  assert.deepEqual(turn.proposals[0].metrics, [{ value: 1200, unit: "lookups a minute" }]);
  await c.call("POST", `/app/interview/sessions/${sid}/proposals/${turn.proposals[0].n}/reject`, { expect: 200 });
  await c.call("POST", `/app/interview/sessions/${sid}/proposals/${turn.proposals[0].n}/reject`, { expect: 409 });

  // Skip to the end; then the session is finished.
  for (let i = 0; i < 10 && turn.kind !== "done"; i++) {
    turn = await c.body("POST", `/app/interview/sessions/${sid}/answer`, { json: { skip: true }, expect: 200 });
  }
  assert.equal(turn.kind, "done");
  await c.call("POST", `/app/interview/sessions/${sid}/answer`, { json: { skip: true }, expect: 409 });
  await c.call("POST", "/app/interview/sessions/ivs_unknown/answer", { json: { skip: true }, expect: 404 });

  // Without fact_ids the server picks; the raw export carries the session.
  const auto = await c.body("POST", "/app/interview/sessions", { expect: 201 });
  assert.ok(["question", "done"].includes(auto.turn.kind));
  const raw = await c.body("GET", "/app/export", { query: { format: "raw" }, expect: 200 });
  assert.ok(raw.interview_sessions.some((s) => s.session_id === sid));
});

test("jobs: open jobs only, paged; one job whatever its status", async () => {
  const c = caller(mockTransport);
  c.setToken((await c.body("POST", "/app/auth/login", { json: creds, expect: 200 })).token);
  const first = await c.body("GET", "/app/jobs", { expect: 200 });
  assert.ok(first.data.every((j) => j.status === "open"));
  assert.ok(first.next_cursor, "the demo has more than one page");
  const second = await c.body("GET", "/app/jobs", { query: { cursor: first.next_cursor }, expect: 200 });
  assert.ok(second.data.every((j) => j.status === "open"));
  await c.call("GET", "/app/jobs", { query: { cursor: "bogus" }, expect: 422 });
  await c.call("GET", "/app/jobs/jp_khetisetu-founding-engineer", { expect: 200 });
  await c.call("GET", "/app/jobs/jp_no-such-job", { expect: 404 });
});

test("tailoring: every line cites verified facts, the planted inflation is dropped, gaps stay off the resume", async () => {
  const c = caller(mockTransport);
  // Start from the untouched demo candidate (the interview test above rewrote one of its bullets).
  c.setToken((await c.body("POST", "/app/auth/login", { json: creds, expect: 200 })).token);
  await c.call("DELETE", "/app/account", { json: { confirm: "DELETE MY DATA" }, expect: 204 });
  c.setToken((await c.body("POST", "/app/auth/login", { json: creds, expect: 200 })).token);
  const facts = (await c.body("GET", "/app/facts", { expect: 200 })).data;
  const byId = new Map(facts.map((f) => [f.id, f]));

  const before = (await c.body("GET", "/app/resumes", { expect: 200 })).data;
  assert.equal(before.length, 1, "the demo starts with one earlier resume");

  await c.call("POST", "/app/resumes", { json: { job_id: "jp_khetisetu-founding-engineer", audience: "startup" }, expect: 409 });
  await c.call("POST", "/app/resumes", { json: { job_id: "jp_bdgcl-assistant-manager-it", audience: "government" }, expect: 422 });
  await c.call("POST", "/app/resumes", { json: { job_id: "jp_no-such-job", audience: "gcc" }, expect: 404 });
  await c.call("POST", "/app/resumes", { json: { job_id: "jp_nordhavn-senior-backend", job_description: "x".repeat(60), audience: "gcc" }, expect: 422 });
  await c.call("POST", "/app/resumes", { json: { job_description: "too short", audience: "gcc" }, expect: 422 });
  await c.call("POST", "/app/resumes", { json: { job_id: "jp_nordhavn-senior-backend", audience: "bank" }, expect: 422 });

  const res = await c.call("POST", "/app/resumes", { json: { job_id: "jp_nordhavn-senior-backend", audience: "gcc", max_pages: 2 }, expect: 201 });
  const r = res.body;
  assert.equal(res.headers.get("Location"), `/app/resumes/${r.id}`);
  assert.match(r.id, /^res_[0-9a-f]{32}$/);
  assert.equal(r.honesty_report.passed, true);
  const lines = [...(r.summary ? [r.summary] : []), ...r.sections.flatMap((s) => s.bullets)];
  for (const b of lines) {
    assert.ok(b.fact_ids.length > 0);
    for (const id of b.fact_ids) assert.equal(byId.get(id)?.status, "verified", `${id} is verified`);
    const known = b.fact_ids.flatMap((id) => [...numbersIn(byId.get(id).text), ...byId.get(id).metrics.map((m) => m.value)]);
    for (const n of numbersIn(b.text)) assert.ok(known.includes(n), `${n} in "${b.text}" is in its cited facts`);
    assert.doesNotMatch(b.text, /\bled\b/i, "no inflated verb on the resume");
  }
  const dropped = r.honesty_report.dropped_bullets.find((d) => /Led a team of 4/.test(d.text));
  assert.ok(dropped, "the planted inflation is reported as dropped");
  assert.match(dropped.reason, /stronger_verb/);
  assert.ok(r.honesty_report.code_checks.some((x) => x.bullet_index === dropped.bullet_index && x.rule === "number_not_in_facts"));
  assert.ok(r.honesty_report.judge.some((j) => j.bullet_index === dropped.bullet_index && !j.supported));

  // Kubernetes is a must-have the candidate has not verified: a gap, never on the resume.
  assert.ok(r.keyword_coverage.missing.includes("Kubernetes"));
  assert.ok(r.gaps.some((g) => g.skill === "Kubernetes" && /verify/.test(g.reason)));
  assert.ok(!lines.some((b) => /kubernetes/i.test(b.text)));
  assert.deepEqual(r.gaps.map((g) => g.skill).sort(), [...r.keyword_coverage.missing].sort());

  const got = await c.call("GET", `/app/resumes/${r.id}`, { expect: 200 });
  assert.deepEqual(got.body, r, "a stored resume never changes");
  assert.ok(got.headers.get("ETag"));
  const pdf = await c.call("GET", `/app/resumes/${r.id}/pdf`, { expect: 200 });
  const head = new TextDecoder().decode(new Uint8Array(await pdf.body.arrayBuffer()).slice(0, 8));
  assert.equal(head.slice(0, 5), "%PDF-");
  await c.call("GET", "/app/resumes/res_missing", { expect: 404 });
  await c.call("GET", "/app/resumes/res_missing/pdf", { expect: 404 });

  const pasted = await c.body("POST", "/app/resumes", {
    json: { job_description: "Senior Software Engineer, Payments Platform. Must have: Java, PostgreSQL, REST APIs, AWS. Good to have: Kafka.", audience: "mnc", max_pages: 1 },
    expect: 201,
  });
  assert.equal(pasted.job_ref.source, "pasted");
  assert.equal(pasted.job_ref.job_id, null);
  assert.equal(pasted.page_count, 1);
  assert.ok(pasted.gaps.some((g) => g.skill === "AWS"));

  const after = (await c.body("GET", "/app/resumes", { expect: 200 })).data;
  assert.equal(after.length, 3);
  assert.equal(after[0].id, pasted.id, "newest first");

  // 20 new resumes per UTC day (two made above, plus none for the seed).
  let last;
  for (let i = 0; i < 19; i++) {
    last = await c.call("POST", "/app/resumes", { json: { job_id: "jp_rupeeloom-backend-java", audience: "startup" } });
  }
  assert.equal(last.status, 429);
  assert.equal(last.body.error, "daily_resume_limit");
  assert.ok(Number(last.headers.get("Retry-After")) >= 1);
});

test("tailoring with nothing verified fails the honesty check and stores nothing", async () => {
  const c = caller(mockTransport);
  c.setToken((await c.body("POST", "/app/auth/signup", { json: creds, expect: 201 })).token);
  const res = await c.call("POST", "/app/resumes", { json: { job_id: "jp_rupeeloom-backend-java", audience: "startup" }, expect: 422 });
  assert.equal(res.body.error, "honesty_check_failed");
  assert.equal(res.body.honesty_report.passed, false);
  assert.ok(res.body.honesty_report.dropped_bullets.length > 0);
  assert.ok(res.body.honesty_report.code_checks.every((x) => x.rule === "missing_fact_ids"));
  assert.equal((await c.body("GET", "/app/resumes", { expect: 200 })).data.length, 0);
  const started = await c.body("POST", "/app/interview/sessions", { expect: 201 });
  assert.equal(started.turn.kind, "done", "nothing to ask about yet");
});
