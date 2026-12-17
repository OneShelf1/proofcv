"use client";

import { useCallback, useEffect, useId, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { ErrorNote, Loading } from "@/components/ui/Feedback";
import { Field, TextInput } from "@/components/ui/Field";
import { api } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import type { ApiKey, ApiKeyCreated, ApiScope } from "@/lib/api/types";
import { formatDate, relativeTime } from "@/lib/format";

const SENSITIVE: ApiScope[] = ["contact:read", "answers:read"];

const SCOPE_INFO: { scope: ApiScope; label: string; detail: string }[] = [
  { scope: "profile:read", label: "Read your profile", detail: "Verified facts and skills. Contact details are redacted." },
  { scope: "resumes:read", label: "Read resumes", detail: "Resumes and their PDFs." },
  { scope: "resumes:write", label: "Make resumes", detail: "Tailor a new resume for a job (20 a day)." },
  { scope: "suggestions:write", label: "Suggest facts", detail: "Propose a fact. It stays pending until you accept it." },
  { scope: "contact:read", label: "Read contact details", detail: "Your name, phone, email, city and links." },
  { scope: "answers:read", label: "Read private form answers", detail: "Notice period, current and expected CTC, cities, work authorization." },
];

function ScopeTag({ scope }: { scope: ApiScope }) {
  const sensitive = SENSITIVE.includes(scope);
  return (
    <span
      className={`mr-1 mb-1 inline-block rounded px-[7px] font-mono text-xs leading-5 font-medium ${
        sensitive ? "bg-amber-chip text-amber-text" : "bg-head text-ink-2"
      }`}
    >
      {scope}
    </span>
  );
}

function CreateKeyDialog({
  open,
  onClose,
  onCreated,
}: {
  open: boolean;
  onClose: () => void;
  onCreated: (k: ApiKeyCreated) => void;
}) {
  const [name, setName] = useState("");
  const [scopes, setScopes] = useState<Set<ApiScope>>(new Set(["profile:read", "resumes:read"]));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [created, setCreated] = useState<ApiKeyCreated | null>(null);
  const [copied, setCopied] = useState(false);
  const warnId = useId();

  function reset() {
    setName("");
    setScopes(new Set(["profile:read", "resumes:read"]));
    setError(null);
    setCreated(null);
    setCopied(false);
  }

  function close() {
    // The full key is dropped from memory as soon as the dialog closes.
    reset();
    onClose();
  }

  function toggle(s: ApiScope, on: boolean) {
    setScopes((prev) => {
      const next = new Set(prev);
      if (on) next.add(s);
      else next.delete(s);
      return next;
    });
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!name.trim()) {
      setError("Give the key a name, such as the app that will use it.");
      return;
    }
    if (scopes.size === 0) {
      setError("Choose at least one scope.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const ordered = SCOPE_INFO.map((s) => s.scope).filter((s) => scopes.has(s));
      const k = await api.createKey({ name: name.trim(), scopes: ordered });
      setCreated(k);
      onCreated(k);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  async function copy() {
    if (!created) return;
    try {
      await navigator.clipboard.writeText(created.key);
      setCopied(true);
    } catch {
      setError("Could not copy. Select the key and copy it yourself.");
    }
  }

  const sensitiveOn = SENSITIVE.some((s) => scopes.has(s));

  return (
    <Dialog
      open={open}
      onClose={close}
      title={created ? "Copy your new key" : "Create an API key"}
      wide
      description={
        created
          ? "This is the only time the key is shown. ProofCV keeps only a hash of it."
          : "A key lets one app read or write what you allow here, through the ProofCV API. You can revoke it at any time."
      }
    >
      {created ? (
        <div className="flex flex-col gap-4">
          <Field label={`Key for “${created.name}”`}>
            <TextInput
              readOnly
              value={created.key}
              className="font-mono text-sm"
              onFocus={(e) => e.currentTarget.select()}
            />
          </Field>
          <div className="flex flex-wrap items-center gap-3">
            <Button variant="primary" onClick={() => void copy()}>
              {copied ? "Copied" : "Copy key"}
            </Button>
            <span role="status" aria-live="polite" className="text-sm text-teal-dark">
              {copied ? "Key copied to the clipboard." : ""}
            </span>
          </div>
          <ErrorNote>{error}</ErrorNote>
          <div className="flex justify-end">
            <Button onClick={close}>Done, I have saved it</Button>
          </div>
        </div>
      ) : (
        <form onSubmit={submit} className="flex flex-col gap-4" noValidate>
          <Field label="Name" hint="Which app or job will use it, for example “ApplyPilot daily job”.">
            <TextInput value={name} maxLength={100} onChange={(e) => setName(e.target.value)} required />
          </Field>
          <fieldset className="flex flex-col gap-1">
            <legend className="mb-1 text-[13px] font-medium text-muted">What this key can do</legend>
            {SCOPE_INFO.filter((s) => !SENSITIVE.includes(s.scope)).map((s) => (
              <ScopeCheckbox key={s.scope} info={s} checked={scopes.has(s.scope)} onChange={toggle} />
            ))}
          </fieldset>
          <fieldset className="flex flex-col gap-1 rounded-[10px] border border-amber-line bg-amber-wash p-3">
            <legend className="px-1 text-[13px] font-semibold text-amber-text">Private data: off unless you need it</legend>
            <p id={warnId} className="px-1 pb-1 text-[13px] leading-relaxed text-amber-ink">
              These give the app your contact details or your private form answers (notice period, CTC). Tick one only for an app
              you trust that needs it, and prefer a separate key just for that.
            </p>
            {SCOPE_INFO.filter((s) => SENSITIVE.includes(s.scope)).map((s) => (
              <ScopeCheckbox key={s.scope} info={s} checked={scopes.has(s.scope)} onChange={toggle} describedBy={warnId} />
            ))}
          </fieldset>
          {sensitiveOn && (
            <p role="alert" className="text-sm font-semibold text-amber-text">
              This key will be able to read private data. Check that is what you want.
            </p>
          )}
          <ErrorNote>{error}</ErrorNote>
          <div className="flex flex-wrap justify-end gap-2">
            <Button onClick={close}>Cancel</Button>
            <Button type="submit" variant="primary" disabled={busy}>
              {busy ? "Creating…" : "Create key"}
            </Button>
          </div>
        </form>
      )}
    </Dialog>
  );
}

function ScopeCheckbox({
  info,
  checked,
  onChange,
  describedBy,
}: {
  info: (typeof SCOPE_INFO)[number];
  checked: boolean;
  onChange: (s: ApiScope, on: boolean) => void;
  describedBy?: string;
}) {
  return (
    <label className="flex min-h-11 cursor-pointer items-start gap-3 rounded-lg px-1 py-2 hover:bg-black/[.03]">
      <input
        type="checkbox"
        className="mt-0.5 size-5 shrink-0 accent-teal"
        checked={checked}
        aria-describedby={describedBy}
        onChange={(e) => onChange(info.scope, e.target.checked)}
      />
      <span className="flex flex-col text-sm">
        <span className="font-semibold">
          {info.label} <span className="font-mono text-xs font-medium text-muted">{info.scope}</span>
        </span>
        <span className="text-[13px] text-muted">{info.detail}</span>
      </span>
    </label>
  );
}

function RevokeButton({ k, onRevoked }: { k: ApiKey; onRevoked: (id: string, at: string) => void }) {
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (k.revoked_at) return <span className="text-sm text-subtle">Revoked {formatDate(k.revoked_at)}</span>;
  async function revoke() {
    setBusy(true);
    setError(null);
    try {
      await api.revokeKey(k.id);
      onRevoked(k.id, new Date().toISOString());
    } catch (err) {
      setError(errorMessage(err));
      setBusy(false);
    }
  }
  return (
    <div className="flex flex-col items-start gap-1">
      {confirming ? (
        <div className="flex flex-wrap gap-1.5">
          <Button size="sm" variant="danger" disabled={busy} onClick={() => void revoke()} aria-label={`Confirm revoking ${k.name}`}>
            {busy ? "Revoking…" : "Confirm revoke"}
          </Button>
          <Button size="sm" disabled={busy} onClick={() => setConfirming(false)}>
            Keep
          </Button>
        </div>
      ) : (
        <Button size="sm" onClick={() => setConfirming(true)} aria-label={`Revoke ${k.name}`}>
          Revoke
        </Button>
      )}
      {error && (
        <span role="alert" className="text-xs text-danger">
          {error}
        </span>
      )}
    </div>
  );
}

export function KeysSection() {
  const [keys, setKeys] = useState<ApiKey[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState(false);

  const load = useCallback(() => {
    api
      .listKeys()
      .then((r) => setKeys(r.data))
      .catch((err) => setError(errorMessage(err)));
  }, []);
  useEffect(() => {
    load();
  }, [load]);

  function revoked(id: string, at: string) {
    setKeys((ks) => ks?.map((k) => (k.id === id ? { ...k, revoked_at: at } : k)) ?? ks);
  }

  function created(k: ApiKeyCreated) {
    // Keep only the metadata; the secret stays inside the dialog until it closes.
    const meta: ApiKey = {
      id: k.id,
      name: k.name,
      prefix: k.prefix,
      scopes: k.scopes,
      created_at: k.created_at,
      last_used_at: k.last_used_at,
      revoked_at: k.revoked_at,
    };
    setKeys((ks) => [meta, ...(ks ?? [])]);
  }

  return (
    <section aria-labelledby="keys-h" className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="keys-h" className="font-display text-xl font-semibold">
          API keys
        </h2>
        <Button variant="primary" onClick={() => setOpen(true)}>
          Create key
        </Button>
      </div>
      <ErrorNote>{error}</ErrorNote>
      {!keys && !error && <Loading label="Loading keys…" />}
      {keys && keys.length === 0 && (
        <p className="rounded-xl border border-line bg-white px-5 py-6 text-sm text-muted">
          No keys yet. Create one for each app that should read your profile, such as ApplyPilot.
        </p>
      )}
      {keys && keys.length > 0 && (
        <>
          <div className="hidden overflow-x-auto rounded-xl border border-line bg-white lg:block">
            <table className="w-full table-fixed border-separate border-spacing-0 text-sm leading-[1.45]">
              <caption className="sr-only">Your API keys</caption>
              <thead>
                <tr>
                  {[
                    ["Name", "w-[26%]"],
                    ["Scopes", "w-[36%]"],
                    ["Created", "w-[13%]"],
                    ["Last used", "w-[12%]"],
                    ["Action", "w-[13%]"],
                  ].map(([h, w]) => (
                    <th
                      key={h}
                      scope="col"
                      className={`${w} border-b border-line bg-head px-4 py-3 text-left text-xs font-semibold tracking-[.04em] text-muted uppercase`}
                    >
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {keys.map((k, i) => {
                  const cell = `${i === keys.length - 1 ? "" : "border-b border-line"} px-4 py-3 align-top ${k.revoked_at ? "text-subtle" : ""}`;
                  return (
                    <tr key={k.id}>
                      <th scope="row" className={`${cell} text-left font-semibold`}>
                        {k.name}
                        <div className="mt-0.5 font-mono text-xs font-normal text-subtle">{k.prefix}…</div>
                      </th>
                      <td className={cell}>
                        {k.scopes.map((s) => (
                          <ScopeTag key={s} scope={s} />
                        ))}
                      </td>
                      <td className={cell}>{formatDate(k.created_at)}</td>
                      <td className={cell}>{relativeTime(k.last_used_at)}</td>
                      <td className={cell}>
                        <RevokeButton k={k} onRevoked={revoked} />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <ul className="flex flex-col gap-3 lg:hidden" aria-label="Your API keys">
            {keys.map((k) => (
              <li key={k.id} className={`flex flex-col gap-2 rounded-xl border border-line bg-white p-4 ${k.revoked_at ? "text-subtle" : ""}`}>
                <div>
                  <div className="font-semibold">{k.name}</div>
                  <div className="font-mono text-xs text-subtle">{k.prefix}…</div>
                </div>
                <div>
                  {k.scopes.map((s) => (
                    <ScopeTag key={s} scope={s} />
                  ))}
                </div>
                <dl className="grid grid-cols-2 gap-2 text-[13px]">
                  <div>
                    <dt className="text-muted">Created</dt>
                    <dd>{formatDate(k.created_at)}</dd>
                  </div>
                  <div>
                    <dt className="text-muted">Last used</dt>
                    <dd>{relativeTime(k.last_used_at)}</dd>
                  </div>
                </dl>
                <RevokeButton k={k} onRevoked={revoked} />
              </li>
            ))}
          </ul>
        </>
      )}
      <p className="text-[13px] text-muted">
        Keys are shown once, then stored only as a hash. <span className="font-mono">answers:read</span> and{" "}
        <span className="font-mono">contact:read</span> are never included by default. Each key: 30 requests a minute, 20 new resumes
        a day.
      </p>
      <CreateKeyDialog open={open} onClose={() => setOpen(false)} onCreated={created} />
    </section>
  );
}
