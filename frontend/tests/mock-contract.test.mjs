/**
 * Runtime contract test for the mock backend: drives src/lib/api/mock/server.ts through the flows the pages use
 * and checks every response against contracts/app-openapi.yaml (status code declared for that path and method,
 * body valid against its schema). Also checks the strictness the honesty and consent rules depend on.
 *
 *   npm test        (node --test; Node 22.18+ strips the TypeScript types of server.ts itself)
 */
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { registerHooks } from "node:module";
import { test } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";
import Ajv2020 from "ajv/dist/2020.js";
import addFormats from "ajv-formats";
import yaml from "js-yaml";

// server.ts imports its seed as `import seed from "./rahul.json"` (bundler style); serve JSON as an ES module,
// and resolve extensionless sibling imports ("./interview") to their .ts files.
registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier.startsWith(".") && context.parentURL?.endsWith(".ts") && !/\.\w+$/.test(specifier)) {
      const candidate = fileURLToPath(new URL(`${specifier}.ts`, context.parentURL));
      if (existsSync(candidate)) return { url: pathToFileURL(candidate).href, shortCircuit: true };
    }
    return nextResolve(specifier, context);
  },
  load(url, context, nextLoad) {
    if (url.startsWith("file:") && url.endsWith(".json")) {
      return { format: "module", source: `export default ${readFileSync(fileURLToPath(url), "utf8")};`, shortCircuit: true };
    }
    return nextLoad(url, context);
  },
});

const spec = yaml.load(readFileSync(new URL("../../contracts/app-openapi.yaml", import.meta.url), "utf8"));
const ajv = new Ajv2020({ strict: false, allErrors: true, validateSchema: false });
addFormats(ajv);
ajv.addSchema({ $id: "https://proofcv.example/app.json", components: spec.components }); // a fictional id, never fetched

const { mockTransport } = await import("../src/lib/api/mock/server.ts");

const templates = Object.keys(spec.paths).map((t) => ({
  t,
  re: new RegExp(`^${t.replace(/\{[^}]+\}/g, "[^/]+")}$`),
}));

function responseSchema(path, method, status) {
  const tpl = templates.find((x) => x.re.test(path));
  assert.ok(tpl, `${method} ${path}: no such path in the contract`);
  const op = spec.paths[tpl.t][method.toLowerCase()];
  assert.ok(op, `${method} ${tpl.t}: no such operation in the contract`);
  let res = op.responses[String(status)];
  assert.ok(res, `${method} ${tpl.t}: status ${status} is not declared in the contract`);
  if (res.$ref) res = res.$ref.split("/").slice(1).reduce((o, k) => o[k], spec);
  return res.content?.["application/json"]?.schema ?? null;
}

const BASE = "https://proofcv.example/app.json";
const compiled = new Map();

function validate(schema, body, where) {
  // Inline response schemas use document-relative refs; point them at the contract registered above.
  const text = JSON.stringify(schema).replaceAll('"#/components/', `"${BASE}#/components/`);
  if (!compiled.has(text)) compiled.set(text, ajv.compile(JSON.parse(text)));
  const check = compiled.get(text);
  assert.ok(check(body), `${where}: ${ajv.errorsText(check.errors)}`);
}

let token = null;
async function call(method, path, { json, form, query, expect } = {}) {
  const res = await mockTransport({ method, path, json, form, query, token });
  const schema = responseSchema(path, method, res.status);
  if (schema) validate(schema, res.body, `${method} ${path} ${res.status}`);
  else assert.equal(res.body, null, `${method} ${path} ${res.status}: expected no body`);
  if (expect !== undefined) assert.equal(res.status, expect, `${method} ${path}: ${JSON.stringify(res.body)}`);
  return res.body;
}

const creds = { email: "candidate@example.com", password: "a-long-test-password" };

test("demo account: facts, suggestions, keys, answers, export all match the contract", async () => {
  token = (await call("POST", "/app/auth/login", { json: creds, expect: 200 })).token;
  await call("GET", "/app/auth/me", { expect: 200 });
  await call("GET", "/app/meta", { expect: 200 });
  await call("GET", "/app/sources", { expect: 200 });
  const facts = await call("GET", "/app/facts", { expect: 200 });
  await call("GET", "/app/facts", { query: { status: "rejected" }, expect: 200 });
  await call("GET", "/app/contact", { expect: 200 });
  await call("GET", "/app/answers", { expect: 200 });

  const f = facts.data.find((x) => x.status === "unverified");
  await call("PATCH", `/app/facts/${f.id}`, { json: { text: "Edited in the candidate's own words." }, expect: 200 });
  await call("POST", `/app/facts/${f.id}/verify`, { expect: 200 });
  await call("POST", `/app/facts/${f.id}/reject`, { expect: 200 });
  await call("POST", `/app/facts/${f.id}/verify`, { expect: 409 });
  await call("POST", `/app/facts/${f.id}/restore`, { expect: 200 });
  await call("POST", "/app/facts/fact_missing/verify", { expect: 404 });

  // FactUpdate is additionalProperties: false and minProperties: 1.
  for (const bad of [{ evidence: { source: "manual", quote: "x", stated_on: null } }, { id: "fact_x" }, { status: "verified" }, { confidence: 1 }, {}]) {
    await call("PATCH", `/app/facts/${f.id}`, { json: bad, expect: 422 });
  }

  const made = await call("POST", "/app/facts", {
    json: { type: "certification", text: "Passed a fictional cloud exam", evidence_quote: "The certificate is in my email." },
    expect: 201,
  });
  assert.equal(made.status, "unverified");
  assert.equal(made.evidence.quote, "The certificate is in my email.");
  const plain = await call("POST", "/app/facts", { json: { type: "skill", text: "Go" }, expect: 201 });
  assert.equal(plain.evidence.quote, "entered by candidate");
  await call("POST", "/app/facts", { json: { type: "skill", text: "Go", confidence: 1 }, expect: 422 });

  // Suggestions: the candidate may drop a suggested skill or number, never add or change one.
  const sugg = await call("GET", "/app/suggestions", { query: { status: "pending" }, expect: 200 });
  const withExtras = sugg.data.find((s) => (s.fact.skills ?? []).length > 0 && (s.fact.metrics ?? []).length > 0);
  assert.ok(withExtras, "the seed has a suggestion with skills and metrics");
  await call("POST", `/app/suggestions/${withExtras.id}/accept`, {
    json: { evidence: "I was on call.", skills: ["Kubernetes"] },
    expect: 422,
  });
  await call("POST", `/app/suggestions/${withExtras.id}/accept`, {
    json: { evidence: "I was on call.", metrics: [{ value: 4, unit: "weeks per month" }] },
    expect: 422,
  });
  const decided = await call("POST", `/app/suggestions/${withExtras.id}/accept`, {
    json: { evidence: "I was on call one week a month.", skills: [], metrics: withExtras.fact.metrics },
    expect: 200,
  });
  assert.deepEqual(decided.fact.skills, []);
  assert.equal(decided.fact.status, "verified");
  await call("POST", `/app/suggestions/${withExtras.id}/reject`, { expect: 409 });
  const other = sugg.data.find((s) => s.id !== withExtras.id);
  await call("POST", `/app/suggestions/${other.id}/reject`, { expect: 200 });

  await call("GET", "/app/keys", { expect: 200 });
  const key = await call("POST", "/app/keys", { json: { name: "Test key", scopes: ["profile:read"] }, expect: 201 });
  await call("DELETE", `/app/keys/${key.id}`, { expect: 204 });

  const answers = await call("GET", "/app/answers", { expect: 200 });
  const update = { ...answers };
  delete update.updated_at;
  await call("PUT", "/app/answers", { json: update, expect: 200 });

  await call("GET", "/app/export", { query: { format: "raw" }, expect: 200 });
  await call("GET", "/app/export", { query: { format: "json_resume" }, expect: 200 });
  await call("POST", "/app/auth/logout", { expect: 204 });
  await call("GET", "/app/auth/me", { expect: 401 });
});

test("fresh account: imports need consent first, and every import result matches the contract", async () => {
  token = (await call("POST", "/app/auth/signup", { json: creds, expect: 201 })).token;
  const pdf = () => {
    const form = new FormData();
    form.append("file", new File([new Uint8Array([37, 80, 68, 70])], "cv.pdf", { type: "application/pdf" }));
    return form;
  };
  await call("POST", "/app/imports/resume", { form: pdf(), expect: 428 });
  await call("POST", "/app/imports/braindump", { json: { text: "Some notes." }, expect: 428 });

  const meta = await call("GET", "/app/meta", { expect: 200 });
  await call("POST", "/app/consent", { json: { version: "1999-01-01" }, expect: 422 });
  await call("POST", "/app/consent", { json: { version: meta.consent_version }, expect: 200 });

  const fromPdf = await call("POST", "/app/imports/resume", { form: pdf(), expect: 201 });
  assert.ok(fromPdf.facts.every((x) => x.status === "unverified"), "imported facts start unverified");
  await call("POST", "/app/imports/github", { json: { username: "example-dev" }, expect: 201 });
  await call("POST", "/app/imports/braindump", { json: { text: "Notes about my work." }, expect: 201 });

  const contact = (await call("GET", "/app/contact", { expect: 200 })).contact;
  await call("PUT", "/app/contact", { json: { ...contact, extra: "x" }, expect: 422 });
  await call("PUT", "/app/contact", { json: { ...contact, email: "not-an-email" }, expect: 422 });
  await call("PUT", "/app/contact", { json: contact, expect: 200 });

  await call("DELETE", "/app/account", { json: { confirm: "delete" }, expect: 422 });
  await call("DELETE", "/app/account", { json: { confirm: "DELETE MY DATA" }, expect: 204 });
  await call("GET", "/app/facts", { expect: 401 });
});

test("the checker itself rejects bodies and status codes the contract does not allow", () => {
  assert.throws(() => validate(responseSchema("/app/facts/fact_x/verify", "POST", 200), { id: "fact_x" }, "broken fact"));
  assert.throws(() => responseSchema("/app/facts/fact_x/verify", "POST", 418), /not declared/);
  assert.throws(() => responseSchema("/app/not-a-route", "GET", 200), /no such path/);
});
