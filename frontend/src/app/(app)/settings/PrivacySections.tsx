"use client";

import Link from "next/link";
import { useCallback, useEffect, useId, useState, type FormEvent } from "react";
import { useAuth } from "@/components/AuthProvider";
import { useMeta } from "@/components/MetaProvider";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { ErrorNote, Loading } from "@/components/ui/Feedback";
import { Field, Select, TextArea, TextInput } from "@/components/ui/Field";
import { api } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { FactExtras } from "@/components/FactExtras";
import type { Answers, AnswersUpdate, ExportFormat, Suggestion, SuggestionAcceptRequest, WorkAuthorization } from "@/lib/api/types";
import { formatDateTime, formatRange } from "@/lib/format";
import { TYPE_LABEL, extrasFor, formatMetric } from "@/lib/facts";

const WORK_AUTH: { value: WorkAuthorization; label: string }[] = [
  { value: "indian_citizen", label: "Indian citizen" },
  { value: "oci_card_holder", label: "OCI card holder" },
  { value: "requires_sponsorship", label: "Needs sponsorship" },
  { value: "other", label: "Other" },
];

const box = "flex min-w-0 flex-col gap-3 rounded-xl border border-line bg-white p-5";

// ------------------------------------------------------------------ answers

type AnswersDraft = {
  notice: string;
  current: string;
  expected: string;
  cities: string;
  relocation: "" | "yes" | "no";
  auth: "" | WorkAuthorization;
};

function toDraft(a: Answers): AnswersDraft {
  return {
    notice: a.notice_period_days?.toString() ?? "",
    current: a.current_ctc_lpa?.toString() ?? "",
    expected: a.expected_ctc_lpa?.toString() ?? "",
    cities: a.preferred_cities.join(", "),
    relocation: a.relocation == null ? "" : a.relocation ? "yes" : "no",
    auth: a.work_authorization ?? "",
  };
}

function fromDraft(d: AnswersDraft): { ok: true; body: AnswersUpdate } | { ok: false; error: string } {
  const num = (s: string) => (s.trim() === "" ? null : Number(s));
  const notice = num(d.notice);
  if (notice !== null && (!Number.isInteger(notice) || notice < 0 || notice > 180)) {
    return { ok: false, error: "Notice period is a whole number of days, 0 to 180." };
  }
  const current = num(d.current);
  const expected = num(d.expected);
  for (const v of [current, expected]) {
    if (v !== null && (!Number.isFinite(v) || v < 0)) return { ok: false, error: "CTC is a number of lakhs per annum, such as 14.5." };
  }
  return {
    ok: true,
    body: {
      notice_period_days: notice,
      current_ctc_lpa: current,
      expected_ctc_lpa: expected,
      preferred_cities: d.cities
        .split(",")
        .map((c) => c.trim())
        .filter(Boolean),
      relocation: d.relocation === "" ? null : d.relocation === "yes",
      work_authorization: d.auth === "" ? null : d.auth,
    },
  };
}

export function AnswersSection() {
  const [answers, setAnswers] = useState<Answers | null>(null);
  const [draft, setDraft] = useState<AnswersDraft | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    api
      .getAnswers()
      .then(setAnswers)
      .catch((err) => setError(errorMessage(err)));
  }, []);

  async function save(e: FormEvent) {
    e.preventDefault();
    if (!draft) return;
    const res = fromDraft(draft);
    if (!res.ok) {
      setError(res.error);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      setAnswers(await api.putAnswers(res.body));
      setDraft(null);
      setSaved(true);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  const show = (v: string | null) => v ?? <span className="font-normal text-subtle">Not answered</span>;
  const set = <K extends keyof AnswersDraft>(k: K, v: AnswersDraft[K]) => setDraft((d) => (d ? { ...d, [k]: v } : d));

  return (
    <section aria-labelledby="answers-h" className={`${box} flex-1 basis-[380px]`}>
      <h2 id="answers-h" className="text-base font-semibold">
        Private form answers
      </h2>
      <p className="text-[13px] text-muted">Encrypted. Never on a resume. Shared only with a key that has answers:read.</p>
      {!answers && !error && <Loading label="Loading answers…" />}
      {answers && !draft && (
        <>
          <dl className="grid grid-cols-1 gap-x-4 gap-y-3 text-sm sm:grid-cols-2">
            {(
              [
                ["Notice period", answers.notice_period_days != null ? `${answers.notice_period_days} days` : null],
                ["Work authorization", WORK_AUTH.find((w) => w.value === answers.work_authorization)?.label ?? null],
                ["Current CTC", answers.current_ctc_lpa != null ? `${answers.current_ctc_lpa} LPA` : null],
                ["Expected CTC", answers.expected_ctc_lpa != null ? `${answers.expected_ctc_lpa} LPA` : null],
                ["Preferred cities", answers.preferred_cities.length ? answers.preferred_cities.join(", ") : null],
                ["Open to relocate", answers.relocation == null ? null : answers.relocation ? "Yes" : "No"],
              ] as const
            ).map(([k, v]) => (
              <div key={k}>
                <dt className="text-[13px] text-muted">{k}</dt>
                <dd className="mt-0.5 font-semibold">{show(v)}</dd>
              </div>
            ))}
          </dl>
          {saved && (
            <p role="status" className="text-sm text-teal-dark">
              Answers saved.
            </p>
          )}
          <Button
            className="self-start"
            onClick={() => {
              setSaved(false);
              setDraft(toDraft(answers));
            }}
          >
            Edit answers
          </Button>
        </>
      )}
      {draft && (
        <form onSubmit={save} className="flex flex-col gap-3" noValidate>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Notice period (days)">
              <TextInput inputMode="numeric" value={draft.notice} onChange={(e) => set("notice", e.target.value)} />
            </Field>
            <Field label="Work authorization">
              <Select value={draft.auth} onChange={(e) => set("auth", e.target.value as AnswersDraft["auth"])}>
                <option value="">Not answered</option>
                {WORK_AUTH.map((w) => (
                  <option key={w.value} value={w.value}>
                    {w.label}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Current CTC (LPA)">
              <TextInput inputMode="decimal" value={draft.current} onChange={(e) => set("current", e.target.value)} />
            </Field>
            <Field label="Expected CTC (LPA)">
              <TextInput inputMode="decimal" value={draft.expected} onChange={(e) => set("expected", e.target.value)} />
            </Field>
            <Field label="Preferred cities" hint="Separate with commas.">
              <TextInput value={draft.cities} onChange={(e) => set("cities", e.target.value)} />
            </Field>
            <Field label="Open to relocate">
              <Select value={draft.relocation} onChange={(e) => set("relocation", e.target.value as AnswersDraft["relocation"])}>
                <option value="">Not answered</option>
                <option value="yes">Yes</option>
                <option value="no">No</option>
              </Select>
            </Field>
          </div>
          <ErrorNote>{error}</ErrorNote>
          <div className="flex flex-wrap gap-2">
            <Button type="submit" variant="primary" disabled={busy}>
              {busy ? "Saving…" : "Save answers"}
            </Button>
            <Button
              onClick={() => {
                setDraft(null);
                setError(null);
              }}
            >
              Cancel
            </Button>
          </div>
        </form>
      )}
      {!draft && <ErrorNote>{error}</ErrorNote>}
    </section>
  );
}

// ------------------------------------------------------------------ suggestions

function SuggestionCard({ s, onDecided }: { s: Suggestion; onDecided: (id: string, outcome: "accepted" | "rejected") => void }) {
  const [accepting, setAccepting] = useState(false);
  const [evidence, setEvidence] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const evId = useId();
  // Accepting verifies every structured field, so each suggested skill and number is shown and can be dropped.
  // Ones whose words are not in the suggested text start unticked: the candidate must opt in to them.
  const haystack = [s.fact.text, s.fact.title ?? "", s.fact.organization ?? ""].join("\n");
  const allExtras = extrasFor({ ...s.fact, type: "bullet" }, haystack);
  const extras = extrasFor(s.fact, haystack);
  const [keepSkills, setKeepSkills] = useState<boolean[]>(() => allExtras.skills.map((x) => x.found));
  const [keepMetrics, setKeepMetrics] = useState<boolean[]>(() => allExtras.metrics.map((x) => x.found));
  const range = s.fact.start_date || s.fact.end_date ? formatRange(s.fact.start_date ?? null, s.fact.end_date ?? null, s.fact.type === "role") : "";

  async function accept(e: FormEvent) {
    e.preventDefault();
    if (!evidence.trim()) {
      setError("Say in your own words what backs this. Without evidence it cannot be added.");
      return;
    }
    const body: SuggestionAcceptRequest = { evidence: evidence.trim() };
    if (s.fact.skills) body.skills = s.fact.skills.filter((_, i) => keepSkills[i]);
    if (s.fact.metrics) body.metrics = s.fact.metrics.filter((_, i) => keepMetrics[i]);
    setBusy(true);
    setError(null);
    try {
      await api.acceptSuggestion(s.id, body);
      onDecided(s.id, "accepted");
    } catch (err) {
      setError(errorMessage(err));
      setBusy(false);
    }
  }

  async function reject() {
    setBusy(true);
    setError(null);
    try {
      await api.rejectSuggestion(s.id);
      onDecided(s.id, "rejected");
    } catch (err) {
      setError(errorMessage(err));
      setBusy(false);
    }
  }

  const isSkill = s.fact.type === "skill";
  return (
    <li className="flex flex-col gap-2 rounded-[10px] border border-amber-line bg-amber-wash p-3.5">
      <div className="text-[13px] font-semibold text-amber-text">Pending · from {s.key_name}</div>
      <div className="text-[15px] font-semibold">
        {TYPE_LABEL[s.fact.type]}: {s.fact.text}
      </div>
      {(s.fact.organization || s.fact.title || range) && (
        <div className="text-[13px] text-amber-ink">{[s.fact.organization, s.fact.title, range].filter(Boolean).join(" · ")}</div>
      )}
      {!accepting && <FactExtras extras={extras} flagNote="Adding the suggestion confirms it too; you can untick it when you add." />}
      <div className="text-[13px] text-amber-ink">
        Reason: <q>{s.reason}</q> Add it only if it is true{isSkill ? ` and you have really used ${s.fact.text}` : ""}.
      </div>
      {accepting ? (
        <form onSubmit={accept} className="flex flex-col gap-2" noValidate>
          {(allExtras.skills.length > 0 || allExtras.metrics.length > 0) && (
            <fieldset className="flex flex-col gap-1 rounded-lg border border-amber-line bg-white px-3 py-2">
              <legend className="px-1 text-[13px] font-semibold text-amber-ink">Keep on the fact (adding verifies these too)</legend>
              {allExtras.skills.map((x, i) => (
                <label key={`s${i}`} className="flex min-h-11 items-center gap-2.5 text-sm">
                  <input
                    type="checkbox"
                    className="size-5 accent-teal"
                    checked={keepSkills[i] ?? false}
                    onChange={(e) => setKeepSkills((k) => k.map((v, j) => (j === i ? e.target.checked : v)))}
                  />
                  <span>
                    Skill: <strong>{x.item}</strong>
                    {!x.found && <span className="text-amber-text"> · not in the text above</span>}
                  </span>
                </label>
              ))}
              {allExtras.metrics.map((x, i) => (
                <label key={`m${i}`} className="flex min-h-11 items-center gap-2.5 text-sm">
                  <input
                    type="checkbox"
                    className="size-5 accent-teal"
                    checked={keepMetrics[i] ?? false}
                    onChange={(e) => setKeepMetrics((k) => k.map((v, j) => (j === i ? e.target.checked : v)))}
                  />
                  <span>
                    Number: <strong>{formatMetric(x.item)}</strong>
                    {!x.found && <span className="text-amber-text"> · not in the text above</span>}
                  </span>
                </label>
              ))}
              <p className="text-xs text-amber-text">Tick only what is true. Anything not in the text starts unticked.</p>
            </fieldset>
          )}
          <Field
            label="What backs this, in your own words"
            hint="Saved as the fact's evidence. Adding it counts as verifying it."
          >
            <TextArea
              id={evId}
              rows={3}
              maxLength={1000}
              value={evidence}
              onChange={(e) => setEvidence(e.target.value)}
              placeholder="For example: I used Kafka consumers for payment events at Rupeeline."
            />
          </Field>
          <ErrorNote>{error}</ErrorNote>
          <div className="flex flex-wrap gap-2">
            <Button type="submit" variant="primary" disabled={busy}>
              {busy ? "Adding…" : "Add to profile"}
            </Button>
            <Button variant="amber" disabled={busy} onClick={() => setAccepting(false)}>
              Cancel
            </Button>
          </div>
        </form>
      ) : (
        <>
          <ErrorNote>{error}</ErrorNote>
          <div className="flex flex-wrap gap-2">
            <Button variant="primary" disabled={busy} onClick={() => setAccepting(true)}>
              Add with evidence
            </Button>
            <Button variant="amber" disabled={busy} onClick={() => void reject()}>
              {busy ? "Rejecting…" : "Reject"}
            </Button>
          </div>
        </>
      )}
    </li>
  );
}

export function SuggestionsSection() {
  const { refresh } = useMeta();
  const [items, setItems] = useState<Suggestion[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState("");

  useEffect(() => {
    api
      .listSuggestions("pending")
      .then((r) => setItems(r.data))
      .catch((err) => setError(errorMessage(err)));
  }, []);

  function decided(id: string, outcome: "accepted" | "rejected") {
    setItems((xs) => xs?.filter((x) => x.id !== id) ?? xs);
    setNote(outcome === "accepted" ? "Added to your profile as a verified fact." : "Suggestion rejected. Nothing was added.");
    if (outcome === "accepted") refresh();
  }

  return (
    <section aria-labelledby="sugg-h" className={`${box} flex-1 basis-[380px]`}>
      <h2 id="sugg-h" className="text-base font-semibold">
        Suggestions from apps
      </h2>
      <p className="text-[13px] text-muted">Apps can suggest a fact. Only you can add it to your profile.</p>
      <p role="status" aria-live="polite" className="text-sm text-teal-dark empty:hidden">
        {note}
      </p>
      <ErrorNote>{error}</ErrorNote>
      {!items && !error && <Loading label="Loading suggestions…" />}
      {items && items.length === 0 && <p className="text-sm text-muted">No pending suggestions.</p>}
      {items && items.length > 0 && (
        <ul className="flex flex-col gap-3">
          {items.map((s) => (
            <SuggestionCard key={s.id} s={s} onDecided={decided} />
          ))}
        </ul>
      )}
    </section>
  );
}

// ------------------------------------------------------------------ export and delete

function filenameFrom(disposition: string | null, format: ExportFormat): string {
  const m = disposition ? /filename="?([^";]+)"?/i.exec(disposition) : null;
  if (m && /^[\w.-]+$/.test(m[1])) return m[1];
  const day = new Date().toISOString().slice(0, 10);
  return `proofcv-export-${format === "raw" ? "raw" : "json-resume"}-${day}.json`;
}

export function DataSection() {
  const { me, forget } = useAuth();
  const [busy, setBusy] = useState<ExportFormat | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const [confirm, setConfirm] = useState("");
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const confirmId = useId();

  const download = useCallback(async (format: ExportFormat) => {
    setBusy(format);
    setError(null);
    try {
      const { data, contentDisposition } = await api.exportData(format);
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filenameFrom(contentDisposition, format);
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }, []);

  async function deleteAll(e: FormEvent) {
    e.preventDefault();
    if (confirm !== "DELETE MY DATA") return;
    setDeleting(true);
    setDeleteError(null);
    try {
      await api.deleteAccount({ confirm: "DELETE MY DATA" });
      forget("/");
    } catch (err) {
      setDeleteError(errorMessage(err));
      setDeleting(false);
    }
  }

  return (
    <section aria-labelledby="data-h" className="flex flex-col gap-4 rounded-xl border border-line bg-white p-5">
      <h2 id="data-h" className="text-base font-semibold">
        Your data
      </h2>
      <div className="flex flex-wrap items-start justify-between gap-6">
        <div className="flex flex-1 basis-[360px] flex-col gap-2.5">
          <p className="text-sm leading-normal text-ink-2">
            Download everything we hold: facts with their evidence, resume versions, form answers and API key names.
          </p>
          <div className="flex flex-wrap gap-2">
            <Button disabled={busy !== null} onClick={() => void download("json_resume")}>
              {busy === "json_resume" ? "Preparing…" : "Export as JSON Resume"}
            </Button>
            <Button disabled={busy !== null} onClick={() => void download("raw")}>
              {busy === "raw" ? "Preparing…" : "Export raw JSON"}
            </Button>
          </div>
          <ErrorNote>{error}</ErrorNote>
          <p className="text-[13px] text-muted">
            {me?.consent ? `Consent given ${formatDateTime(me.consent.consent_at)}. ` : "You have not given consent to imports yet. "}
            <Link href="/import#consent-h">Read the privacy notice</Link>
          </p>
        </div>
        <div className="flex flex-1 basis-[320px] flex-col gap-2.5 rounded-[10px] border border-danger-line bg-danger-wash p-4">
          <h3 className="text-[15px] font-semibold text-danger-ink">Delete everything</h3>
          <p className="text-[13px] leading-normal text-danger-ink">
            Removes your account, all facts, sources, resume versions, form answers, contact details and API keys. This cannot be undone.
          </p>
          <Button variant="danger" className="self-start" onClick={() => setOpen(true)}>
            Delete my data
          </Button>
        </div>
      </div>
      <Dialog
        open={open}
        onClose={() => {
          setOpen(false);
          setConfirm("");
          setDeleteError(null);
        }}
        title="Delete everything?"
        description="Your account, facts, sources, resumes, form answers, contact details and API keys are deleted at once. Apps using your keys stop working. Export first if you want a copy."
      >
        <form onSubmit={deleteAll} className="flex flex-col gap-4" noValidate>
          <Field label={<>Type <span className="font-mono font-semibold text-ink">DELETE MY DATA</span> to confirm</>}>
            <TextInput
              id={confirmId}
              value={confirm}
              onChange={(e) => setConfirm(e.target.value)}
              autoComplete="off"
              autoCapitalize="characters"
              spellCheck={false}
            />
          </Field>
          <ErrorNote>{deleteError}</ErrorNote>
          <div className="flex flex-wrap justify-end gap-2">
            <Button
              onClick={() => {
                setOpen(false);
                setConfirm("");
              }}
            >
              Cancel
            </Button>
            <Button type="submit" variant="danger" disabled={confirm !== "DELETE MY DATA" || deleting}>
              {deleting ? "Deleting…" : "Delete everything"}
            </Button>
          </div>
        </form>
      </Dialog>
    </section>
  );
}
