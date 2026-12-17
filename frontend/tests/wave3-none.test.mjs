/**
 * Wave 3 mock backend with AI_PROVIDER=none: the interview asks a fixed question and the candidate's own
 * answer becomes the proposal word for word; tailoring uses the verified facts as written, with no summary
 * and no judge. Runs in its own process (node --test isolates files), so the provider can be set first.
 */
import assert from "node:assert/strict";
import { test } from "node:test";
import { caller } from "./helpers/contract.mjs";

process.env.NEXT_PUBLIC_MOCK_AI_PROVIDER = "none";
const { mockTransport } = await import("../src/lib/api/mock/server.ts");

const creds = { email: "candidate@example.com", password: "a-long-test-password" };

test("none mode: fixed questions, then the answers come back for the candidate to write the bullet", async () => {
  const c = caller(mockTransport);
  c.setToken((await c.body("POST", "/app/auth/login", { json: creds, expect: 200 })).token);
  assert.equal((await c.body("GET", "/app/meta", { expect: 200 })).ai_provider, "none");
  const { session_id: sid, turn } = await c.body("POST", "/app/interview/sessions", { expect: 201 });
  assert.equal(turn.kind, "question");
  assert.equal(turn.question, "What did you personally do?");
  const a1 = "I wrote the settlement file parsers for 3 banks";
  const a3 = "Ops stopped matching files by hand";
  let next = await c.body("POST", `/app/interview/sessions/${sid}/answer`, { json: { text: a1 }, expect: 200 });
  assert.match(next.question, /How big was it/);
  next = await c.body("POST", `/app/interview/sessions/${sid}/answer`, { json: { dont_know: true }, expect: 200 });
  next = await c.body("POST", `/app/interview/sessions/${sid}/answer`, { json: { text: a3 }, expect: 200 });
  assert.equal(next.kind, "proposal");
  const p = next.proposals[0];
  assert.equal(p.text, `${a1}. ${a3}.`, "code joins the answers; it writes nothing of its own");
  assert.ok(p.evidence_quote.includes(a1) && p.evidence_quote.includes(a3));
  assert.deepEqual(p.metrics, [], "no structured number from code");
  const after = await c.body("POST", `/app/interview/sessions/${sid}/answer`, { json: { skip: true }, expect: 200 });
  assert.equal(after.kind, "question");
  assert.notEqual(after.target_fact_id, turn.target_fact_id, "after a proposal the interview moves on");
});

test("none mode: tailoring uses verified facts as written, no summary, no judge, nothing inflated", async () => {
  const c = caller(mockTransport);
  c.setToken((await c.body("POST", "/app/auth/login", { json: creds, expect: 200 })).token);
  const facts = (await c.body("GET", "/app/facts", { query: { status: "verified" }, expect: 200 })).data;
  const r = await c.body("POST", "/app/resumes", { json: { job_id: "jp_rupeeloom-backend-java", audience: "startup", max_pages: 1 }, expect: 201 });
  assert.equal(r.summary, null);
  assert.deepEqual(r.honesty_report.judge, []);
  assert.deepEqual(r.honesty_report.dropped_bullets, []);
  const texts = new Set(facts.map((f) => f.text));
  for (const s of r.sections.filter((x) => x.name !== "Skills")) {
    for (const b of s.bullets) assert.ok(texts.has(b.text), `"${b.text}" is a verified fact word for word`);
  }
  assert.equal(r.sections[0].name, "Skills");
  assert.equal(r.sections[1].name, "Projects", "startups lead with projects");
});
