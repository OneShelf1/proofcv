"use client";

import Link from "next/link";
import { useCallback, useEffect, useId, useRef, useState, type DragEvent, type FormEvent, type ReactNode } from "react";
import { useAuth } from "@/components/AuthProvider";
import { useMeta } from "@/components/MetaProvider";
import { Button, buttonClass } from "@/components/ui/Button";
import { ErrorNote, PageHeader } from "@/components/ui/Feedback";
import { Field, TextArea, TextInput } from "@/components/ui/Field";
import { api } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import type { AnswersSuggestion, AppMeta, ImportResult, Source } from "@/lib/api/types";
import { formatDateTime, plural } from "@/lib/format";

type Outcome = { id: number; label: string; result?: ImportResult; error?: string };

const WORK_AUTH_LABEL: Record<string, string> = {
  indian_citizen: "Indian citizen",
  oci_card_holder: "OCI card holder",
  requires_sponsorship: "Needs sponsorship",
  other: "Other",
};

function whoSeesIt(provider: AppMeta["ai_provider"] | undefined): string {
  if (provider === "none") {
    return "No AI provider is switched on: code finds the facts. Apps you give a key to read what that key allows.";
  }
  if (provider === "ollama") {
    return "A local model (Ollama) on the ProofCV server reads your text to find facts, without contact details. Apps you give a key to read what that key allows.";
  }
  return "Anthropic's Claude reads your text to find facts, without contact details. Apps you give a key to read what that key allows.";
}

function ConsentNotice({ meta }: { meta: AppMeta | null }) {
  const { me, setMe } = useAuth();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const consented = !!me?.consent_current;
  const stale = !!me?.consent && !me.consent_current;

  async function agree(checked: boolean) {
    if (!checked || consented || !meta || !me) return;
    setBusy(true);
    setError(null);
    try {
      const consent = await api.recordConsent({ version: meta.consent_version });
      setMe({ ...me, consent, consent_current: true });
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  const items: [string, string][] = [
    [
      "What we keep",
      "The text extracted from your files and notes (with contact details removed) and the facts found in it, each with the exact words it came from. Not the files themselves.",
    ],
    ["Contact details", "Name, phone, email and links are encrypted and added only when your PDF is made. They are never sent to the AI."],
    ["Who sees it", whoSeesIt(meta?.ai_provider)],
    ["Your control", "Correct any fact, export everything as JSON, or delete everything with one button in Settings."],
  ];

  return (
    <section aria-labelledby="consent-h" className="flex flex-col gap-4 rounded-xl border border-line bg-white p-5 sm:p-6">
      <h2 id="consent-h" className="font-display text-xl font-semibold">
        Before your first upload
      </h2>
      {stale && (
        <p className="rounded-lg border border-amber-line bg-amber-wash px-3 py-2 text-sm text-amber-ink">
          This notice changed since you agreed on {formatDateTime(me?.consent?.consent_at)}. Read it and agree again to keep
          importing.
        </p>
      )}
      <div className="grid gap-x-8 gap-y-4 text-sm leading-normal sm:grid-cols-2">
        {items.map(([h, body]) => (
          <div key={h}>
            <div className="mb-1 font-semibold">{h}</div>
            <div className="text-ink-2">{body}</div>
          </div>
        ))}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line pt-4">
        <label className="flex min-h-11 items-center gap-2.5 text-[15px]">
          <input
            type="checkbox"
            className="size-5 accent-teal"
            checked={consented}
            disabled={consented || busy || !meta}
            onChange={(e) => void agree(e.target.checked)}
          />
          I have read this and agree
        </label>
        <div className="text-[13px] text-teal-dark" role="status" aria-live="polite">
          {busy
            ? "Recording your consent…"
            : consented && me?.consent
              ? (
                  <>
                    Consent recorded {formatDateTime(me.consent.consent_at)} · To withdraw, <Link href="/settings#data-h">delete your data</Link>
                  </>
                )
              : <span className="text-muted">Uploads turn on once you agree.</span>}
        </div>
      </div>
      <ErrorNote>{error}</ErrorNote>
    </section>
  );
}

function Card({ title, lead, children }: { title: string; lead: ReactNode; children: ReactNode }) {
  return (
    <div className="flex flex-col gap-3 rounded-xl border border-line bg-white p-5">
      <h2 className="text-base font-semibold">{title}</h2>
      <p className="text-sm leading-normal text-muted">{lead}</p>
      {children}
    </div>
  );
}

function OutcomeList({ items }: { items: Outcome[] }) {
  if (items.length === 0) return null;
  return (
    <ul className="flex flex-col gap-2 text-[13px]" aria-live="polite">
      {items.map((o) => (
        <li key={o.id} className="flex flex-col gap-0.5">
          <div className="flex flex-wrap justify-between gap-x-3">
            <span className="break-all">{o.label}</span>
            {o.result ? (
              <span className="font-semibold text-teal-dark">
                {plural(o.result.facts_found, "fact")} found
                {o.result.merged > 0 && `, ${o.result.merged} already known`}
              </span>
            ) : o.error ? (
              <span className="font-semibold text-danger">Not imported</span>
            ) : (
              <span className="text-muted">Reading…</span>
            )}
          </div>
          {o.error && <span className="text-danger">{o.error}</span>}
          {o.result?.warnings.map((w) => (
            <span key={w} className="text-amber-text">
              {w}
            </span>
          ))}
        </li>
      ))}
    </ul>
  );
}

function DropZone({
  accept,
  multiple,
  noun,
  onFiles,
  describedBy,
  disabled,
}: {
  accept: string;
  multiple: boolean;
  noun: string;
  onFiles: (files: File[]) => void;
  describedBy?: string;
  /** Before consent: a disabled <fieldset> does not stop drag-and-drop on a <div>, so the zone checks too. */
  disabled: boolean;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  function drop(e: DragEvent) {
    // Always prevent the default, so a refused file is not opened by the browser instead.
    e.preventDefault();
    setOver(false);
    if (disabled) return;
    const fs = Array.from(e.dataTransfer.files);
    if (fs.length) onFiles(multiple ? fs : fs.slice(0, 1));
  }
  return (
    <div
      onDragOver={(e) => {
        e.preventDefault();
        if (disabled) {
          e.dataTransfer.dropEffect = "none";
          return;
        }
        setOver(true);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={drop}
      aria-disabled={disabled || undefined}
      className={`rounded-[10px] border-[1.5px] border-dashed px-4 py-4 text-center text-sm text-muted ${
        disabled ? "cursor-not-allowed border-control bg-head" : over ? "border-teal bg-teal-wash" : "border-[#B9BDB5]"
      }`}
    >
      Drop {noun} here or{" "}
      <button
        type="button"
        disabled={disabled}
        onClick={() => !disabled && input.current?.click()}
        aria-describedby={describedBy}
        className="inline-flex min-h-11 items-center font-semibold text-teal underline underline-offset-2 hover:text-teal-dark disabled:cursor-not-allowed disabled:text-muted disabled:no-underline"
      >
        choose {multiple ? "files" : "file"}
      </button>
      <input
        ref={input}
        type="file"
        accept={accept}
        multiple={multiple}
        disabled={disabled}
        tabIndex={-1}
        aria-hidden="true"
        className="sr-only"
        onChange={(e) => {
          const fs = Array.from(e.target.files ?? []);
          e.target.value = "";
          if (fs.length && !disabled) onFiles(fs);
        }}
      />
    </div>
  );
}

function hasAnswers(s: AnswersSuggestion | undefined): s is AnswersSuggestion {
  if (!s) return false;
  return (
    s.notice_period_days != null ||
    s.current_ctc_lpa != null ||
    s.expected_ctc_lpa != null ||
    !!s.preferred_cities?.length ||
    s.relocation != null ||
    !!s.work_authorization
  );
}

function SuggestedAnswers({ suggestion, from, onDone }: { suggestion: AnswersSuggestion; from: string; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const rows: [string, string][] = [];
  if (suggestion.notice_period_days != null) rows.push(["Notice period", `${suggestion.notice_period_days} days`]);
  if (suggestion.current_ctc_lpa != null) rows.push(["Current CTC", `${suggestion.current_ctc_lpa} LPA`]);
  if (suggestion.expected_ctc_lpa != null) rows.push(["Expected CTC", `${suggestion.expected_ctc_lpa} LPA`]);
  if (suggestion.preferred_cities?.length) rows.push(["Preferred cities", suggestion.preferred_cities.join(", ")]);
  if (suggestion.relocation != null) rows.push(["Open to relocate", suggestion.relocation ? "Yes" : "No"]);
  if (suggestion.work_authorization) rows.push(["Work authorization", WORK_AUTH_LABEL[suggestion.work_authorization] ?? suggestion.work_authorization]);
  if (rows.length === 0) return null;

  async function save() {
    setBusy(true);
    setError(null);
    try {
      const cur = await api.getAnswers();
      await api.putAnswers({
        notice_period_days: suggestion.notice_period_days ?? cur.notice_period_days,
        current_ctc_lpa: suggestion.current_ctc_lpa ?? cur.current_ctc_lpa,
        expected_ctc_lpa: suggestion.expected_ctc_lpa ?? cur.expected_ctc_lpa,
        // An empty suggested list means "none found", not "clear my saved cities".
        preferred_cities: suggestion.preferred_cities?.length ? suggestion.preferred_cities : cur.preferred_cities,
        relocation: suggestion.relocation ?? cur.relocation,
        work_authorization: suggestion.work_authorization ?? cur.work_authorization,
      });
      setSaved(true);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex flex-col gap-3 rounded-[10px] border border-line bg-ground p-4">
      <div className="text-sm font-semibold">Form answers found in {from}</div>
      <p className="text-[13px] text-muted">
        These are not facts and never go on a resume. Save them to your private form answers (encrypted, shared only with a key
        that has answers:read), or leave them out.
      </p>
      <dl className="grid grid-cols-1 gap-2 text-sm sm:grid-cols-2">
        {rows.map(([k, v]) => (
          <div key={k}>
            <dt className="text-[13px] text-muted">{k}</dt>
            <dd className="font-semibold">{v}</dd>
          </div>
        ))}
      </dl>
      <ErrorNote>{error}</ErrorNote>
      {saved ? (
        <p role="status" className="text-sm text-teal-dark">
          Saved to your private form answers. <Link href="/settings#answers-h">Review them</Link>
        </p>
      ) : (
        <div className="flex flex-wrap gap-2">
          <Button variant="primary" disabled={busy} onClick={() => void save()}>
            {busy ? "Saving…" : "Save as private answers"}
          </Button>
          <Button onClick={onDone}>Leave them out</Button>
        </div>
      )}
    </div>
  );
}

export function ImportView() {
  const { me } = useAuth();
  const { meta, refresh } = useMeta();
  const consented = !!me?.consent_current;
  const [resumes, setResumes] = useState<Outcome[]>([]);
  const [linkedin, setLinkedin] = useState<Outcome[]>([]);
  const [github, setGithub] = useState<Outcome[]>([]);
  const [dump, setDump] = useState<Outcome[]>([]);
  const [username, setUsername] = useState("");
  const [ghBusy, setGhBusy] = useState(false);
  const [ghError, setGhError] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [dumpBusy, setDumpBusy] = useState(false);
  const [dumpError, setDumpError] = useState<string | null>(null);
  const [answers, setAnswers] = useState<{ id: number; from: string; suggestion: AnswersSuggestion } | null>(null);
  const [sources, setSources] = useState<Source[] | null>(null);
  const seq = useRef(0);
  const lockedId = useId();
  const maxChars = meta?.limits.braindump_max_chars ?? 20000;

  const loadSources = useCallback(() => {
    api
      .listSources()
      .then((r) => setSources(r.data))
      .catch(() => setSources(null));
  }, []);
  useEffect(() => {
    loadSources();
  }, [loadSources]);

  async function run(
    setList: (fn: (o: Outcome[]) => Outcome[]) => void,
    label: string,
    call: () => Promise<ImportResult>,
    from = label,
  ): Promise<ImportResult | null> {
    const id = ++seq.current;
    setList((o) => [...o, { id, label }]);
    try {
      const result = await call();
      setList((o) => o.map((x) => (x.id === id ? { ...x, result } : x)));
      // Any import can find a notice period or CTC (resumes often state them): offer them, never save silently.
      if (hasAnswers(result.private_answers_suggested)) {
        setAnswers({ id, from, suggestion: result.private_answers_suggested });
      }
      refresh();
      loadSources();
      return result;
    } catch (err) {
      setList((o) => o.map((x) => (x.id === id ? { ...x, error: errorMessage(err) } : x)));
      return null;
    }
  }

  async function uploadResumes(files: File[]) {
    if (!consented) return;
    const max = meta?.limits.resume_upload_max_bytes ?? 5242880;
    for (const f of files) {
      const lower = f.name.toLowerCase();
      if (!lower.endsWith(".pdf") && !lower.endsWith(".docx")) {
        setResumes((o) => [...o, { id: ++seq.current, label: f.name, error: "Choose a PDF or DOCX file." }]);
        continue;
      }
      if (f.size > max) {
        setResumes((o) => [...o, { id: ++seq.current, label: f.name, error: "This file is over 5 MB." }]);
        continue;
      }
      await run(setResumes, f.name, () => api.importResume(f));
    }
  }

  async function uploadLinkedin(files: File[]) {
    if (!consented) return;
    const f = files[0];
    if (!f) return;
    if (!f.name.toLowerCase().endsWith(".zip")) {
      setLinkedin((o) => [...o, { id: ++seq.current, label: f.name, error: "Upload the ZIP file LinkedIn sent you." }]);
      return;
    }
    if (f.size > (meta?.limits.linkedin_zip_max_bytes ?? 10485760)) {
      setLinkedin((o) => [...o, { id: ++seq.current, label: f.name, error: "This file is over 10 MB." }]);
      return;
    }
    await run(setLinkedin, f.name, () => api.importLinkedin(f));
  }

  async function importGithub(e: FormEvent) {
    e.preventDefault();
    if (!consented) return;
    const u = username.trim();
    if (!/^[A-Za-z0-9](-?[A-Za-z0-9]){0,38}$/.test(u)) {
      setGhError("A GitHub username is 1 to 39 letters, digits or single hyphens.");
      return;
    }
    setGhError(null);
    setGhBusy(true);
    // The username is contact data: it goes in the request body, never in the URL or the results list.
    await run(setGithub, "Public repositories", () => api.importGithub({ username: u }), "your GitHub repositories");
    setGhBusy(false);
  }

  async function importDump(e: FormEvent) {
    e.preventDefault();
    if (!consented) return;
    if (!text.trim()) {
      setDumpError("Paste or type some notes first.");
      return;
    }
    if (text.length > maxChars) {
      setDumpError(`Keep it under ${maxChars.toLocaleString("en-IN")} characters.`);
      return;
    }
    setDumpError(null);
    setDumpBusy(true);
    const result = await run(setDump, "Your notes", () => api.importBraindump({ text }), "your notes");
    setDumpBusy(false);
    if (result) setText("");
  }

  const done = [...resumes, ...linkedin, ...github, ...dump].filter((o) => o.result);
  const found = done.reduce((n, o) => n + (o.result?.facts_found ?? 0), 0);
  const merged = done.reduce((n, o) => n + (o.result?.merged ?? 0), 0);
  const totalFromSources = sources?.reduce((n, s) => n + s.fact_count, 0) ?? 0;

  return (
    <>
      <PageHeader
        title="Bring in your history"
        lead="ProofCV reads only what you give it. It never logs in to or scrapes LinkedIn, Naukri or any job site."
      />
      <ConsentNotice meta={meta} />

      {!consented && (
        <p id={lockedId} className="text-sm text-muted">
          Uploads are off until you agree to the notice above.
        </p>
      )}
      <fieldset disabled={!consented} aria-describedby={!consented ? lockedId : undefined} className="min-w-0">
        <legend className="sr-only">Sources</legend>
        <div className="grid gap-4 lg:grid-cols-2">
          <Card title="Old resumes" lead="PDF or DOCX. Older versions help too.">
            <DropZone
              accept=".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
              multiple
              noun="files"
              disabled={!consented}
              onFiles={(fs) => void uploadResumes(fs)}
            />
            <OutcomeList items={resumes} />
          </Card>

          <Card
            title="LinkedIn data export"
            lead="On LinkedIn: Settings › Data privacy › Get a copy of your data. Upload the ZIP. We read Positions, Education, Skills, Projects and Certifications."
          >
            <DropZone
              accept=".zip,application/zip"
              multiple={false}
              noun="the ZIP"
              disabled={!consented}
              onFiles={(fs) => void uploadLinkedin(fs)}
            />
            <OutcomeList items={linkedin} />
          </Card>

          <Card title="GitHub" lead="Your public repositories, read through GitHub's public API. No login. Forks are skipped.">
            <form onSubmit={importGithub} className="flex flex-wrap items-end gap-2" noValidate>
              <Field label="Username" className="min-w-0 flex-1 basis-48" error={ghError}>
                <TextInput
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  autoComplete="off"
                  autoCapitalize="none"
                  spellCheck={false}
                  maxLength={39}
                />
              </Field>
              <Button type="submit" variant="primary" disabled={ghBusy}>
                {ghBusy ? "Importing…" : "Import"}
              </Button>
            </form>
            <OutcomeList items={github} />
          </Card>

          <Card title="Brain dump" lead="Paste anything: appraisal notes, project write-ups, old emails. Leave out other people's details.">
            <form onSubmit={importDump} className="flex flex-col gap-2" noValidate>
              <Field label="Your notes" error={dumpError}>
                <TextArea rows={4} value={text} onChange={(e) => setText(e.target.value)} className="resize-y" />
              </Field>
              <div className="flex flex-wrap items-center justify-between gap-2 text-[13px]">
                <span className={text.length > maxChars ? "text-danger" : "text-muted"}>
                  {text.length.toLocaleString("en-IN")} of {maxChars.toLocaleString("en-IN")} characters
                </span>
                <Button type="submit" disabled={dumpBusy}>
                  {dumpBusy ? "Finding facts…" : "Find facts"}
                </Button>
              </div>
            </form>
            <OutcomeList items={dump} />
          </Card>
        </div>
      </fieldset>

      {answers && (
        <SuggestedAnswers key={answers.id} suggestion={answers.suggestion} from={answers.from} onDone={() => setAnswers(null)} />
      )}

      {done.length > 0 ? (
        <section
          aria-live="polite"
          className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-amber-line bg-amber-wash px-5 py-4"
        >
          <p className="flex-1 basis-[420px] text-[15px] leading-normal text-amber-ink">
            {plural(found, "fact")} found in {plural(done.length, "source")}. They start as <strong>unverified</strong> and stay off
            every resume until you tick them.{merged > 0 && ` ${plural(merged, "duplicate")} ${merged === 1 ? "was" : "were"} merged.`}
          </p>
          <Link href="/profile" className={buttonClass("primary", "md", "text-white no-underline hover:text-white")}>
            Review facts
          </Link>
        </section>
      ) : sources && sources.length > 0 ? (
        <section className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-line bg-white px-5 py-4">
          <p className="flex-1 basis-[420px] text-[15px] leading-normal text-ink-2">
            So far you have imported {plural(sources.length, "source")} with {plural(totalFromSources, "fact")}. Unverified facts stay off
            every resume until you tick them.
          </p>
          <Link href="/profile" className={buttonClass("primary", "md", "text-white no-underline hover:text-white")}>
            Review facts
          </Link>
        </section>
      ) : null}
    </>
  );
}
