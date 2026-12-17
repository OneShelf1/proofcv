/**
 * Unit tests for the pure fact helpers behind the honesty UI: which skills and numbers on a fact are not in
 * its words (shown and flagged before Verify or accepting a suggestion), and the fact form's number parsing.
 */
import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { registerHooks } from "node:module";
import { test } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

// The app imports siblings without extensions (bundler style); let Node find the .ts file.
registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier.startsWith(".") && context.parentURL?.endsWith(".ts") && !/\.\w+$/.test(specifier)) {
      const candidate = fileURLToPath(new URL(`${specifier}.ts`, context.parentURL));
      if (existsSync(candidate)) return { url: pathToFileURL(candidate).href, shortCircuit: true };
    }
    return nextResolve(specifier, context);
  },
});

const { mentionsSkill, numbersIn, extrasFor, reviewHint } = await import("../src/lib/facts.ts");
const { toPayload, draftFrom } = await import("../src/lib/factDraft.ts");

test("skills are matched on whole words, tolerant of punctuation", () => {
  assert.equal(mentionsSkill("Built services in Node.js and Go", "NodeJS"), true);
  assert.equal(mentionsSkill("Built services in NodeJS", "Node.js"), true);
  assert.equal(mentionsSkill("Wrote C++ tools", "C++"), true);
  assert.equal(mentionsSkill("Trained on Java/Spring; bug fixes", "Spring Boot"), false);
  assert.equal(mentionsSkill("A good team", "Go"), false);
  assert.equal(mentionsSkill("Deployed to Kubernetes", "kubernetes"), true);
});

test("numbers are read with Indian and k/lakh forms", () => {
  assert.deepEqual(numbersIn("cut 48 hours to 6"), [48, 6]);
  assert.ok(numbersIn("about 20,000 refunds").includes(20000));
  assert.ok(numbersIn("1,20,000 users").includes(120000));
  assert.ok(numbersIn("20k events").includes(20000));
  assert.ok(numbersIn("1.2 lakh orders").includes(120000));
  assert.ok(!numbersIn("20 kafka topics").includes(20000));
});

test("extras flag skills and numbers that are not in the words", () => {
  const x = extrasFor(
    { type: "bullet", text: "Handled on-call incidents, 1 week every month.", skills: ["PagerDuty"], metrics: [{ value: 1, unit: "week" }, { value: 40, unit: "%" }] },
    "Handled on-call incidents, 1 week every month.",
  );
  assert.deepEqual(x.skills.map((s) => s.found), [false]);
  assert.deepEqual(x.metrics.map((m) => m.found), [true, false]);
  // A skill fact naming only itself is not repeated as a chip.
  assert.equal(extrasFor({ type: "skill", text: "Apache Kafka", skills: ["Apache Kafka"] }, "Apache Kafka").skills.length, 0);
});

test("an unverified fact with a hidden skill gets a review hint", () => {
  const fact = {
    id: "f1", type: "bullet", text: "Trained on Java/Spring; bug fixes and production support", organization: null, title: null,
    start_date: null, end_date: null, metrics: [], skills: ["Spring Boot"],
    evidence: { source: "resume_pdf", quote: "Trained on Java/Spring; bug fixes and production support", stated_on: null },
    status: "unverified", confidence: 0.9, visibility: "resume", source_id: null, created_at: "2026-12-17T00:00:00Z", verified_at: null,
  };
  assert.match(reviewHint(fact, [fact]) ?? "", /not in its words/);
  assert.doesNotMatch(reviewHint({ ...fact, skills: ["Java"] }, [fact]) ?? "", /not in its words/);
});

test("the fact form never turns an empty or odd value into a number", () => {
  const base = { ...draftFrom(), text: "Cut p95 latency" };
  assert.equal(toPayload({ ...base, metrics: [{ value: "", unit: "ms" }] }).ok, false);
  assert.equal(toPayload({ ...base, metrics: [{ value: "   ", unit: "ms" }] }).ok, false);
  assert.equal(toPayload({ ...base, metrics: [{ value: "1e3", unit: "ms" }] }).ok, false);
  assert.equal(toPayload({ ...base, metrics: [{ value: "0x10", unit: "ms" }] }).ok, false);
  assert.equal(toPayload({ ...base, metrics: [{ value: "300", unit: "" }] }).ok, false);
  const ok = toPayload({ ...base, metrics: [{ value: "1,20,000", unit: "users" }, { value: "", unit: "" }] });
  assert.ok(ok.ok);
  assert.deepEqual(ok.body.metrics, [{ value: 120000, unit: "users" }]);
  assert.equal("evidence_quote" in ok.body, false);
  const withEv = toPayload({ ...base, evidence: "  From my appraisal letter. " });
  assert.equal(withEv.body.evidence_quote, "From my appraisal letter.");
});
