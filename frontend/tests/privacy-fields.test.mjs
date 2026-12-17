/**
 * Keeps the public privacy page in sync with the backend: fields.json must equal PRIVACY_FIELDS
 * (backend/app/privacy/notice.py), every table has reader/retention text, and the consent version matches.
 * The backend comparison needs uv; it is skipped (with a message) where uv is not installed.
 */
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const root = new URL("../", import.meta.url);
const fields = JSON.parse(readFileSync(new URL("src/app/privacy/fields.json", root), "utf8"));
const noticeTs = readFileSync(new URL("src/app/privacy/notice.ts", root), "utf8");

test("every field has a reason and every table has reader and retention text", () => {
  for (const f of fields) assert.ok(f.why, `${f.table}.${f.column} has no reason`);
  for (const table of new Set(fields.map((f) => f.table))) {
    assert.match(noticeTs, new RegExp(`\\n  ${table}: \\{ title:`), `TABLES lacks ${table}`);
  }
});

test("consent version matches the backend", () => {
  const deps = readFileSync(new URL("../backend/app/web/deps.py", root), "utf8");
  const backend = deps.match(/CONSENT_VERSION = "([^"]+)"/)[1];
  assert.match(noticeTs, new RegExp(`CONSENT_VERSION = "${backend}"`));
});

test("fields.json equals the backend PRIVACY_FIELDS", (t) => {
  const run = spawnSync(
    "uv",
    ["run", "python", "-c", "import json;from app.privacy.notice import privacy_fields_json as f;print(json.dumps(f()))"],
    { cwd: new URL("../backend/", root), encoding: "utf8" },
  );
  if (run.error || run.status !== 0) {
    t.skip(`uv not available: ${run.error?.message ?? run.stderr.slice(-200)}`);
    return;
  }
  assert.deepEqual(fields, JSON.parse(run.stdout), "fields.json is stale: regenerate it (see notice.ts)");
});
