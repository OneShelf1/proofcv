/**
 * The interview's accept / edit / verify sequence (decideProposal, used by InterviewView), against a fake API that
 * behaves like the backend interview service: accept creates the fact already VERIFIED and rejects the old bullet.
 * The rule under test: text the candidate did not approve is never verified, even for a moment, and a failure
 * reports exactly what is on the profile.
 */
import assert from "node:assert/strict";
import { test } from "node:test";
import "./helpers/contract.mjs"; // registers the TypeScript import hooks

const { decideProposal, DecisionError } = await import("../src/lib/interview.ts");

const original = {
  id: "fact_old",
  type: "bullet",
  text: "Worked on the payouts service.",
  organization: "Rupeeline Technologies Pvt Ltd",
  title: "Backend Engineer",
  start_date: "2023-04",
  end_date: null,
  metrics: [],
  skills: [],
  evidence: { source: "resume_pdf", quote: "Worked on the payouts service.", stated_on: null },
  status: "verified",
  confidence: 0.9,
  visibility: "resume",
  source_id: null,
  created_at: "2026-12-16T05:00:00Z",
  verified_at: "2026-12-16T05:10:00Z",
};

const proposal = {
  n: 0,
  status: "pending",
  replaces_fact_id: "fact_old",
  text: "Built the payouts retry job in Go that handles about 3,000 failed payouts a day.",
  metrics: [{ value: 3000, unit: "failed payouts per day" }],
  skills: ["Go"],
  evidence_quote: "I built the retry job in Go, about 3,000 failed payouts a day",
};

/** A fake of the backend: accept verifies at once (backend/app/interview/service.py), like the real service. */
function fakeApi({ fail = {} } = {}) {
  const facts = new Map([[original.id, { ...original }]]);
  const calls = [];
  let next = 1;
  const maybeFail = (name) => {
    if (fail[name]) throw new Error(`${name} failed`);
  };
  const api = {
    facts,
    calls,
    async acceptProposal(_sid, n) {
      calls.push(["accept", n]);
      maybeFail("accept");
      const f = { ...original, id: `fact_new${next++}`, text: proposal.text, status: "verified", replaces_fact_id: "fact_old" };
      facts.set(f.id, f);
      facts.get("fact_old").status = "rejected";
      return { proposal: { ...proposal, status: "accepted" }, fact: f };
    },
    async rejectProposal(_sid, n) {
      calls.push(["rejectProposal", n]);
      maybeFail("rejectProposal");
      return { proposal: { ...proposal, status: "rejected" }, fact: null };
    },
    async createFact(body) {
      calls.push(["create", body.text]);
      maybeFail("create");
      const f = { ...original, ...body, id: `fact_new${next++}`, status: "unverified", verified_at: null };
      delete f.evidence_quote;
      f.evidence = { source: "manual", quote: body.evidence_quote, stated_on: null };
      facts.set(f.id, f);
      return f;
    },
    async verifyFact(id) {
      calls.push(["verify", id]);
      maybeFail("verify");
      const f = facts.get(id);
      f.status = "verified";
      return f;
    },
    async rejectFact(id) {
      calls.push(["rejectFact", id]);
      maybeFail("rejectFact");
      const f = facts.get(id);
      f.status = "rejected";
      return f;
    },
  };
  return api;
}

const base = { sessionId: "ivs_1", proposal, original, answers: ["I built the retry job in Go", "about 3,000 failed payouts a day"], today: "2026-12-17" };
const verifiedTexts = (api) => [...api.facts.values()].filter((f) => f.status === "verified").map((f) => f.text);

test("Accept and verify, unedited: accept only, no extra verify when the server already verified", async () => {
  const api = fakeApi();
  const { fact, own } = await decideProposal(api, base);
  assert.equal(own, false);
  assert.equal(fact.status, "verified");
  assert.deepEqual(api.calls, [["accept", 0]]);
});

test("Edit: the proposal text is never verified; the candidate's version is created, verified, then the old bullet rejected", async () => {
  const api = fakeApi();
  const edited = "Built the payouts retry job in Go for about 3,000 failed payouts a day.";
  const { fact, own } = await decideProposal(api, { ...base, edited });
  assert.equal(own, true);
  assert.equal(fact.text, edited);
  assert.ok(!api.calls.some(([c]) => c === "accept"), "accept would verify the unapproved proposal text");
  assert.deepEqual(api.calls.map(([c]) => c), ["create", "verify", "rejectFact", "rejectProposal"]);
  assert.deepEqual(verifiedTexts(api), [edited]);
  assert.equal(api.facts.get("fact_old").status, "rejected");
  // Code copies the hard fields from the original; the evidence is the candidate's own answers.
  assert.equal(fact.organization, original.organization);
  assert.equal(fact.title, original.title);
  assert.match(fact.evidence.quote, /^stated in interview on 2026-12-17: I built the retry job in Go/);
  assert.deepEqual(fact.skills, ["Go"]);
});

test("Edit that drops a number or skill also drops it from metrics and skills", async () => {
  const api = fakeApi();
  const { fact } = await decideProposal(api, { ...base, edited: "Built the payouts retry job." });
  assert.deepEqual(fact.metrics, []);
  assert.deepEqual(fact.skills, []);
});

test("None mode (write your own) with the joined answers changed goes the own-version way", async () => {
  const api = fakeApi();
  const joined = { ...proposal, text: "I built the retry job in Go. about 3,000 failed payouts a day", metrics: [], skills: [] };
  const { own } = await decideProposal(api, { ...base, proposal: joined, edited: "Built the payouts retry job in Go." });
  assert.equal(own, true);
  assert.ok(!verifiedTexts(api).includes(joined.text));
});

test("A failing save leaves the old bullet verified and nothing new verified", async () => {
  const api = fakeApi({ fail: { create: true } });
  await assert.rejects(
    decideProposal(api, { ...base, edited: "Built the payouts retry job in Go." }),
    (err) => err instanceof DecisionError && err.saved === "none",
  );
  assert.deepEqual(verifiedTexts(api), [original.text]);
});

test("A failing verify leaves the new fact unverified and the old bullet verified", async () => {
  const api = fakeApi({ fail: { verify: true } });
  await assert.rejects(
    decideProposal(api, { ...base, edited: "Built the payouts retry job in Go." }),
    (err) => err instanceof DecisionError && err.saved === "unverified" && err.fact?.status === "unverified",
  );
  assert.deepEqual(verifiedTexts(api), [original.text]);
});

test("A failure after verify reports the new fact as verified", async () => {
  const api = fakeApi({ fail: { rejectFact: true } });
  await assert.rejects(
    decideProposal(api, { ...base, edited: "Built the payouts retry job in Go." }),
    (err) => err instanceof DecisionError && err.saved === "verified",
  );
});

test("A failing accept reports that nothing was saved", async () => {
  const api = fakeApi({ fail: { accept: true } });
  await assert.rejects(decideProposal(api, base), (err) => err instanceof DecisionError && err.saved === "none");
});
