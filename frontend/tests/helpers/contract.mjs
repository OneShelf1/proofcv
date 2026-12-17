/**
 * Shared harness for the contract tests: loads contracts/app-openapi.yaml, lets Node import the app's
 * TypeScript modules (extensionless sibling imports, JSON seeds as ES modules), and validates mock responses
 * against the declared status codes and schemas.
 */
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { registerHooks } from "node:module";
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
  load(url, context, nextLoad) {
    if (url.startsWith("file:") && url.endsWith(".json")) {
      return { format: "module", source: `export default ${readFileSync(fileURLToPath(url), "utf8")};`, shortCircuit: true };
    }
    return nextLoad(url, context);
  },
});

export const spec = yaml.load(readFileSync(new URL("../../../contracts/app-openapi.yaml", import.meta.url), "utf8"));
const BASE = "https://proofcv.example/app.json"; // a fictional schema id, never fetched
const ajv = new Ajv2020({ strict: false, allErrors: true, validateSchema: false });
addFormats(ajv);
ajv.addSchema({ $id: BASE, components: spec.components });

const templates = Object.keys(spec.paths).map((t) => ({ t, re: new RegExp(`^${t.replace(/\{[^}]+\}/g, "[^/]+")}$`) }));

export function responseSchema(path, method, status) {
  const tpl = templates.find((x) => x.re.test(path));
  assert.ok(tpl, `${method} ${path}: no such path in the contract`);
  const op = spec.paths[tpl.t][method.toLowerCase()];
  assert.ok(op, `${method} ${tpl.t}: no such operation in the contract`);
  let res = op.responses[String(status)];
  assert.ok(res, `${method} ${tpl.t}: status ${status} is not declared in the contract`);
  if (res.$ref) res = res.$ref.split("/").slice(1).reduce((o, k) => o[k], spec);
  return res.content ?? null;
}

const compiled = new Map();
export function validate(schema, body, where) {
  const text = JSON.stringify(schema).replaceAll('"#/components/', `"${BASE}#/components/`);
  if (!compiled.has(text)) compiled.set(text, ajv.compile(JSON.parse(text)));
  const check = compiled.get(text);
  assert.ok(check(body), `${where}: ${ajv.errorsText(check.errors)}`);
}

/** A caller bound to one mock session: every response is checked against the contract. */
export function caller(mockTransport) {
  let token = null;
  async function call(method, path, { json, query, expect } = {}) {
    const res = await mockTransport({ method, path, json, query, token });
    const content = responseSchema(path, method, res.status);
    if (content?.["application/json"]) validate(content["application/json"].schema, res.body, `${method} ${path} ${res.status}`);
    else if (content?.["application/pdf"]) assert.ok(res.body instanceof Blob, `${method} ${path}: expected a PDF`);
    else assert.equal(res.body, null, `${method} ${path} ${res.status}: expected no body`);
    if (expect !== undefined) assert.equal(res.status, expect, `${method} ${path}: ${JSON.stringify(res.body)}`);
    return res;
  }
  return {
    call,
    body: async (...args) => (await call(...args)).body,
    setToken: (t) => {
      token = t;
    },
  };
}
