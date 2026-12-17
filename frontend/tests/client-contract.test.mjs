/**
 * Runtime check of the typed client (src/lib/api/client.ts) against contracts/app-openapi.yaml: every call
 * must use a path and method the contract declares, only declared query parameters (and every required one),
 * and a JSON body valid against the operation's request schema. The compile-time check in
 * client.typecheck.ts cannot see paths, methods or query strings; this does.
 */
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { registerHooks } from "node:module";
import { test } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";
import Ajv2020 from "ajv/dist/2020.js";
import addFormats from "ajv-formats";
import yaml from "js-yaml";

registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier.startsWith(".") && context.parentURL?.endsWith(".ts") && !/\.\w+$/.test(specifier)) {
      const candidate = fileURLToPath(new URL(`${specifier}.ts`, context.parentURL));
      if (existsSync(candidate)) return { url: pathToFileURL(candidate).href, shortCircuit: true };
    }
    return nextResolve(specifier, context);
  },
});

process.env.NEXT_PUBLIC_API_MOCK = "0";
process.env.NEXT_PUBLIC_API_URL = "https://api.proofcv.example";

const spec = yaml.load(readFileSync(new URL("../../contracts/app-openapi.yaml", import.meta.url), "utf8"));
const BASE = "https://proofcv.example/app.json"; // a fictional schema id, never fetched
const ajv = new Ajv2020({ strict: false, allErrors: true, validateSchema: false });
addFormats(ajv);
ajv.addSchema({ $id: BASE, components: spec.components });

const sent = [];
globalThis.fetch = async (url, init) => {
  sent.push({ url: new URL(url), method: init.method, body: init.body });
  return new Response("{}", { status: 200, headers: { "Content-Type": "application/json" } });
};

const { setSession } = await import("../src/lib/session.ts");
const { api } = await import("../src/lib/api/client.ts");
setSession({ token: "test-token", expiresAt: "2999-01-01T00:00:00Z" });

const deref = (o) => (o && o.$ref ? o.$ref.split("/").slice(1).reduce((x, k) => x[k], spec) : o);
const templates = Object.keys(spec.paths).map((t) => ({ t, re: new RegExp(`^${t.replace(/\{[^}]+\}/g, "[^/]+")}$`) }));

function checkRequest({ url, method, body }) {
  const where = `${method} ${url.pathname}`;
  const tpl = templates.find((x) => x.re.test(url.pathname));
  assert.ok(tpl, `${where}: path not in the contract`);
  const item = spec.paths[tpl.t];
  const op = item[method.toLowerCase()];
  assert.ok(op, `${where}: method not in the contract for ${tpl.t}`);
  const params = [...(item.parameters ?? []), ...(op.parameters ?? [])].map(deref).filter((p) => p.in === "query");
  for (const key of url.searchParams.keys()) {
    assert.ok(params.some((p) => p.name === key), `${where}: query parameter "${key}" is not declared`);
  }
  for (const p of params.filter((p) => p.required)) {
    assert.ok(url.searchParams.has(p.name), `${where}: required query parameter "${p.name}" is missing`);
  }
  const rb = deref(op.requestBody);
  if (body instanceof FormData) {
    assert.ok(rb?.content?.["multipart/form-data"], `${where}: sends multipart but the contract does not take it`);
  } else if (typeof body === "string") {
    const schema = rb?.content?.["application/json"]?.schema;
    assert.ok(schema, `${where}: sends JSON but the contract takes no JSON body`);
    const text = JSON.stringify(schema).replaceAll('"#/components/', `"${BASE}#/components/`);
    const check = ajv.compile(JSON.parse(text));
    assert.ok(check(JSON.parse(body)), `${where}: ${ajv.errorsText(check.errors)}`);
  } else {
    assert.ok(!rb?.required, `${where}: the contract requires a body`);
  }
}

test("every client call matches a contract operation, its query parameters and its request schema", async () => {
  const file = new File([new Uint8Array([1])], "cv.pdf", { type: "application/pdf" });
  const calls = [
    () => api.signup({ email: "candidate@example.com", password: "a-long-test-password" }),
    () => api.login({ email: "candidate@example.com", password: "a-long-test-password" }),
    () => api.me(),
    () => api.recordConsent({ version: "2026-12-01" }),
    () => api.meta(),
    () => api.importResume(file),
    () => api.importLinkedin(new File([new Uint8Array([1])], "export.zip")),
    () => api.importGithub({ username: "example-dev" }),
    () => api.importBraindump({ text: "Notes about my work." }),
    () => api.listSources(),
    () => api.listFacts(),
    () => api.listFacts({ status: "rejected", type: "skill", q: "go" }),
    () => api.createFact({ type: "skill", text: "Go", evidence_quote: "Used it daily at work." }),
    () => api.updateFact("fact_1", { text: "Edited" }),
    () => api.verifyFact("fact_1"),
    () => api.rejectFact("fact_1"),
    () => api.restoreFact("fact_1"),
    () => api.getContact(),
    () => api.getAnswers(),
    () => api.putAnswers({ notice_period_days: 60, current_ctc_lpa: null, expected_ctc_lpa: null, preferred_cities: [], relocation: null, work_authorization: null }),
    () => api.listKeys(),
    () => api.createKey({ name: "Test", scopes: ["profile:read"] }),
    () => api.revokeKey("key_1"),
    () => api.listSuggestions(),
    () => api.acceptSuggestion("sug_1", { evidence: "I did this.", skills: [], metrics: [] }),
    () => api.rejectSuggestion("sug_1"),
    () => api.exportData("raw"),
    () => api.exportData("json_resume"),
    () => api.deleteAccount({ confirm: "DELETE MY DATA" }),
    () => api.startInterview(),
    () => api.startInterview({ fact_ids: ["fact_1"] }),
    () => api.answerInterview("ivs_1", { text: "I wrote the parsers." }),
    () => api.answerInterview("ivs_1", { dont_know: true }),
    () => api.answerInterview("ivs_1", { skip: true }),
    () => api.acceptProposal("ivs_1", 0),
    () => api.rejectProposal("ivs_1", 1),
    () => api.listJobs(),
    () => api.listJobs("c4"),
    () => api.getJob("jp_backend-engineer-go"),
    () => api.listResumes(),
    () => api.createResume({ job_id: "jp_backend-engineer-go", audience: "gcc", max_pages: 1 }),
    () => api.createResume({ job_description: "Backend engineer. Must have: Java, PostgreSQL, REST APIs, AWS.", audience: "startup" }),
    () => api.getResume("res_0123456789abcdef0123456789abcdef"),
    () => api.resumePdf("res_0123456789abcdef0123456789abcdef"),
    () => api.logout(),
  ];
  for (const c of calls) await c();
  assert.equal(sent.length, calls.length);
  for (const req of sent) {
    assert.equal(req.url.origin, "https://api.proofcv.example");
    checkRequest(req);
  }
});

test("the checker rejects a wrong path, method, query parameter or body", () => {
  const u = (p) => new URL(`https://api.proofcv.example${p}`);
  assert.throws(() => checkRequest({ url: u("/app/fact"), method: "GET" }), /path not in the contract/);
  assert.throws(() => checkRequest({ url: u("/app/facts/fact_1"), method: "PUT", body: "{}" }), /method not in the contract/);
  assert.throws(() => checkRequest({ url: u("/app/facts?bogus=1"), method: "GET" }), /not declared/);
  assert.throws(() => checkRequest({ url: u("/app/export"), method: "GET" }), /required query parameter/);
  assert.throws(() => checkRequest({ url: u("/app/facts/fact_1"), method: "PATCH", body: JSON.stringify({ status: "verified" }) }));
});
