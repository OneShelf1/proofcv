"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { useMeta } from "@/components/MetaProvider";
import { Button, buttonClass } from "@/components/ui/Button";
import { ErrorNote, Loading, PageHeader, StatusText } from "@/components/ui/Feedback";
import { TextArea } from "@/components/ui/Field";
import { api } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import type { AppMeta, Fact, InterviewAnswer, InterviewProposal, InterviewTurnIn } from "@/lib/api/types";
import { formatMetric } from "@/lib/facts";
import { formatDate } from "@/lib/format";
import { buildQueue, decideProposal, DecisionError, pickWeakest, progressOf, unbackedNumbers, weaknesses } from "@/lib/interview";

type Entry =
  | { kind: "ai"; text: string }
  | { kind: "you"; text: string }
  | { kind: "note"; text: string }
  | { kind: "bullet"; text: string };

type Provider = AppMeta["ai_provider"];

function leadFor(p: Provider | undefined): string {
  if (p === "none") {
    return "AI is switched off: a few fixed questions about each vague bullet, then you write the clearer version yourself. Nothing is added for you.";
  }
  const who = p === "ollama" ? "A local model" : "Claude";
  return `${who} asks one question at a time about your vaguest bullets. It never suggests a number.`;
}

const bubble = {
  ai: "self-start max-w-[85%] rounded-xl rounded-tl-sm bg-head px-3.5 py-2.5 text-[15px] leading-normal text-ink",
  you: "self-end max-w-[85%] rounded-xl rounded-tr-sm bg-teal text-white px-3.5 py-2.5 text-[15px] leading-normal",
  note: "self-center rounded-full border border-teal-line bg-teal-wash px-3 py-1 text-[13px] text-teal-dark",
  bullet: "self-stretch border-t border-line pt-3 text-[13px] text-subtle",
} as const;

export function InterviewView() {
  const { meta, refresh: refreshMeta } = useMeta();
  const provider = meta?.ai_provider;
  const none = provider === "none";

  const [facts, setFacts] = useState<Fact[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [planned, setPlanned] = useState<Fact[]>([]);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [turn, setTurn] = useState<InterviewTurnIn | null>(null);
  const [asked, setAsked] = useState<string[]>([]);
  const [log, setLog] = useState<Entry[]>([]);
  const [answers, setAnswers] = useState<Record<string, string[]>>({});
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [rewritten, setRewritten] = useState(0);
  const [announce, setAnnounce] = useState("");
  const answerRef = useRef<HTMLTextAreaElement>(null);
  const proposalRef = useRef<HTMLHeadingElement>(null);
  const logEnd = useRef<HTMLDivElement>(null);

  const [loadTick, setLoadTick] = useState(0);
  useEffect(() => {
    let cancelled = false;
    api
      .listFacts({ status: "verified" })
      .then((res) => {
        if (cancelled) return;
        setFacts(res.data);
        setLoadError(null);
      })
      .catch((err) => !cancelled && setLoadError(errorMessage(err)));
    return () => {
      cancelled = true;
    };
  }, [loadTick]);

  /** Back to the start screen with fresh facts (verified rewrites have replaced their old bullets). */
  function reset() {
    setSessionId(null);
    setTurn(null);
    setAsked([]);
    setLog([]);
    setError(null);
    setFacts(null);
    setLoadTick((t) => t + 1);
  }

  const lookup = useMemo(() => {
    const m = new Map<string, Fact>();
    for (const f of facts ?? []) m.set(f.id, f);
    if (turn?.target_fact) m.set(turn.target_fact.id, turn.target_fact);
    return m;
  }, [facts, turn]);

  const preview = useMemo(() => pickWeakest(facts ?? []), [facts]);
  const finished = turn?.kind === "done";
  const current = turn && turn.kind !== "done" ? (turn.target_fact_id ?? null) : null;
  const queue = buildQueue(sessionId ? planned : preview, asked, current, finished, lookup);
  const progress = progressOf(turn, queue);
  const target = current ? lookup.get(current) : undefined;
  const pending = turn?.kind === "proposal" ? (turn.proposals ?? []).filter((p) => p.status === "pending") : [];
  // A code-built proposal (AI off) is the candidate's answers joined: they write the bullet themselves.
  const writeOwn = none || !!turn?.write_own_text;

  useEffect(() => {
    logEnd.current?.scrollIntoView({ block: "nearest" });
  }, [log]);

  const receive = useCallback(
    (next: InterviewTurnIn) => {
      setTurn(next);
      const id = next.target_fact_id ?? next.target_fact?.id ?? null;
      if (next.target_fact) {
        const tf = next.target_fact;
        setFacts((fs) => (fs && !fs.some((f) => f.id === tf.id) ? [...fs, tf] : fs));
      }
      if (id) setAsked((a) => (a.includes(id) ? a : [...a, id]));
      if (next.kind === "question" && next.question) {
        // A divider when the conversation moves to another bullet (the first one is under "Working on").
        const isNew = id !== null && asked.length > 0 && !asked.includes(id);
        const text = next.question;
        setLog((l) => [
          ...l,
          ...(isNew && id ? [{ kind: "bullet" as const, text: `Next bullet: “${lookup.get(id)?.text ?? next.target_fact?.text ?? "from your profile"}”` }] : []),
          { kind: "ai" as const, text },
        ]);
        setAnnounce(text);
        requestAnimationFrame(() => answerRef.current?.focus());
      } else if (next.kind === "proposal") {
        setAnnounce(none || next.write_own_text ? "Write the new bullet from your answers." : "A rewrite is ready to check.");
        requestAnimationFrame(() => {
          proposalRef.current?.focus();
          proposalRef.current?.scrollIntoView({ block: "nearest" });
        });
      } else if (next.kind === "done") {
        setLog((l) => [...l, { kind: "note", text: "Interview finished." }]);
        setAnnounce("Interview finished.");
      }
    },
    [asked, lookup, none],
  );

  async function start() {
    setBusy(true);
    setError(null);
    try {
      const ids = preview.map((f) => f.id);
      const res = await api.startInterview(ids.length > 0 ? { fact_ids: ids } : undefined);
      setPlanned(preview);
      setSessionId(res.session_id);
      setAsked([]);
      setLog([]);
      setAnswers({});
      setRewritten(0);
      receive(res.turn);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  async function send(body: InterviewAnswer, shown: string, kind: "you" | "note" = "you") {
    if (!sessionId) return;
    setBusy(true);
    setError(null);
    try {
      const next = await api.answerInterview(sessionId, body);
      if (shown) setLog((l) => [...l, { kind, text: shown }]);
      if ("text" in body && current) {
        const t = body.text;
        setAnswers((a) => ({ ...a, [current]: [...(a[current] ?? []), t] }));
      }
      setDraft("");
      receive(next);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  function submitAnswer(e: FormEvent) {
    e.preventDefault();
    const text = draft.trim();
    if (!text) {
      setError("Write an answer, or choose I don't know.");
      answerRef.current?.focus();
      return;
    }
    void send({ text }, text);
  }

  /** After every proposal in the turn is decided, move on to the next bullet. */
  async function afterDecision(note: string, remaining: number) {
    setLog((l) => [...l, { kind: "note", text: note }]);
    if (remaining === 0 && sessionId) await send({ skip: true }, "");
  }

  function markDecided(n: number, status: InterviewProposal["status"]) {
    setTurn((t) => (t && t.proposals ? { ...t, proposals: t.proposals.map((p) => (p.n === n ? { ...p, status } : p)) } : t));
  }

  async function acceptAndVerify(p: InterviewProposal, edited?: string) {
    if (!sessionId) return;
    setBusy(true);
    setError(null);
    try {
      const oldId = p.replaces_fact_id ?? current;
      const { own } = await decideProposal(api, {
        sessionId,
        proposal: p,
        edited,
        original: oldId ? lookup.get(oldId) : undefined,
        answers: answers[current ?? ""] ?? [],
        today: new Date().toISOString().slice(0, 10),
      });
      markDecided(p.n, "accepted");
      setRewritten((r) => r + 1);
      refreshMeta();
      setBusy(false);
      await afterDecision(
        own
          ? "Saved your version and verified it. It replaces the old bullet on new resumes."
          : "Saved and verified. It replaces the old bullet on new resumes.",
        pending.length - 1,
      );
    } catch (err) {
      setBusy(false);
      if (!(err instanceof DecisionError)) {
        setError(errorMessage(err));
        return;
      }
      const msg = errorMessage(err.cause);
      if (err.saved === "none") setError(`${msg} Nothing was saved; your old bullet is unchanged.`);
      else if (err.saved === "unverified") setError(`${msg} The new bullet is saved but not verified yet: verify it on your profile.`);
      else {
        refreshMeta();
        setError(`${msg} The new bullet is saved and verified on your profile; check there that the old bullet is rejected.`);
      }
    }
  }

  async function keepOriginal(p: InterviewProposal) {
    if (!sessionId) return;
    setBusy(true);
    setError(null);
    try {
      await api.rejectProposal(sessionId, p.n);
      markDecided(p.n, "rejected");
      setBusy(false);
      await afterDecision("Kept the original bullet.", pending.length - 1);
    } catch (err) {
      setBusy(false);
      setError(errorMessage(err));
    }
  }


  return (
    <>
      <PageHeader
        title="Profile interview"
        lead={leadFor(provider)}
        aside={
          sessionId && progress.total > 0 && !finished ? (
            <p className="text-sm text-muted">
              Bullet{" "}
              <strong className="text-ink">
                {Math.max(progress.n, 1)} of {progress.total}
              </strong>
            </p>
          ) : undefined
        }
      />
      <p className="sr-only" role="status" aria-live="polite">
        {announce}
      </p>

      {loadError && <ErrorNote>{loadError}</ErrorNote>}
      {!facts && !loadError && <Loading label="Finding your vaguest bullets…" />}

      {facts && !sessionId && (
        <Intro preview={preview} none={none} busy={busy} error={error} onStart={() => void start()} />
      )}

      {sessionId && (
        <div className="flex flex-wrap items-start gap-6">
          <section
            aria-label="Conversation"
            className="flex min-w-0 flex-[3_1_460px] flex-col rounded-xl border border-line bg-white"
          >
            {target && !finished && (
              <p className="border-b border-line px-5 py-4 text-sm leading-normal">
                <span className="text-muted">Working on:</span>{" "}
                <span className="font-semibold text-ink">“{target.text}”</span>
              </p>
            )}
            <div role="log" aria-label="Questions and answers" className="flex max-h-[60vh] min-h-48 flex-col gap-3 overflow-y-auto px-5 py-4">
              {log.map((e, i) => (
                <p key={i} className={bubble[e.kind]}>
                  {e.kind === "you" && <span className="sr-only">You: </span>}
                  {e.kind === "ai" && <span className="sr-only">{none ? "Question: " : "Interviewer: "}</span>}
                  {e.text}
                </p>
              ))}
              <div ref={logEnd} />
            </div>

            {turn?.kind === "question" && (
              <form onSubmit={submitAnswer} className="flex flex-col gap-3 border-t border-line px-5 py-4">
                <label htmlFor="answer" className="text-[13px] font-medium text-muted">
                  Your answer
                </label>
                <div className="flex flex-col gap-2 sm:flex-row sm:items-start">
                  <TextArea
                    id="answer"
                    ref={answerRef}
                    rows={2}
                    maxLength={5000}
                    value={draft}
                    onChange={(e) => setDraft(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                        e.preventDefault();
                        e.currentTarget.form?.requestSubmit();
                      }
                    }}
                    placeholder="Type your answer"
                    aria-describedby="answer-hint"
                    disabled={busy}
                    className="min-h-11 flex-1"
                  />
                  <Button type="submit" variant="primary" disabled={busy} className="sm:self-stretch">
                    {busy ? "Sending…" : "Send"}
                  </Button>
                </div>
                <p id="answer-hint" className="text-[13px] text-subtle">
                  {none
                    ? "Your answers are kept as the evidence for the bullet you write next. Say “I don't know” rather than guess a number."
                    : "Your own words are kept as the evidence. Say “I don't know” rather than guess a number."}{" "}
                  Enter sends; Shift+Enter adds a line.
                </p>
                <div className="flex flex-wrap gap-2">
                  <Button disabled={busy} onClick={() => void send({ dont_know: true }, "I don't know.")}>
                    I don&apos;t know
                  </Button>
                  <Button disabled={busy} onClick={() => void send({ skip: true }, "Skipped this bullet.", "note")}>
                    Skip this bullet
                  </Button>
                </div>
              </form>
            )}

            {finished && (
              <div className="flex flex-col gap-3 border-t border-line px-5 py-4">
                <p className="text-[15px]">
                  {rewritten > 0
                    ? `Done. ${rewritten} bullet${rewritten === 1 ? " was" : "s were"} rewritten and verified; the old wording is kept as rejected.`
                    : "Done. Your bullets stay as they were."}
                </p>
                <div className="flex flex-wrap gap-2">
                  <Link href="/tailor" className={buttonClass("primary")}>
                    Tailor a resume
                  </Link>
                  <Link href="/profile" className={buttonClass("secondary")}>
                    Review your profile
                  </Link>
                  <Button onClick={reset} disabled={busy}>
                    Start another interview
                  </Button>
                </div>
              </div>
            )}
            {error && (
              <div className="px-5 pb-4">
                <ErrorNote>{error}</ErrorNote>
              </div>
            )}
          </section>

          <aside className="flex min-w-0 flex-[2_1_320px] flex-col gap-4">
            {turn?.kind === "proposal" &&
              (turn.proposals ?? []).map((p, i) => (
                <ProposalCard
                  key={p.n}
                  proposal={p}
                  original={lookup.get(p.replaces_fact_id ?? current ?? "")}
                  answers={answers[current ?? ""] ?? []}
                  writeOwn={writeOwn}
                  note={turn.note}
                  busy={busy}
                  headingRef={i === 0 ? proposalRef : undefined}
                  onAccept={(edited) => void acceptAndVerify(p, edited)}
                  onKeep={() => void keepOriginal(p)}
                />
              ))}
            <section aria-labelledby="queue-h" className="flex flex-col gap-3 rounded-xl border border-line bg-white p-5">
              <h2 id="queue-h" className="text-base font-semibold">
                Vague bullets
              </h2>
              <ol className="flex list-decimal flex-col gap-2 pl-5 text-sm leading-normal">
                {queue.map((q) => (
                  <li key={q.id} aria-current={q.state === "now" ? "step" : undefined}>
                    {q.state === "now" ? <strong>{q.text}</strong> : <span className={q.state === "done" ? "text-subtle" : "text-ink-2"}>{q.text}</span>}
                    <span className={q.state === "now" ? "text-teal-dark" : "text-subtle"}>
                      {q.state === "done" ? " · done" : q.state === "now" ? " · now" : ""}
                    </span>
                  </li>
                ))}
              </ol>
            </section>
          </aside>
        </div>
      )}
    </>
  );
}

function Intro({
  preview,
  none,
  busy,
  error,
  onStart,
}: {
  preview: Fact[];
  none: boolean;
  busy: boolean;
  error: string | null;
  onStart: () => void;
}) {
  if (preview.length === 0) {
    return (
      <section className="flex flex-col gap-3 rounded-xl border border-line bg-white p-6">
        <h2 className="text-base font-semibold">Nothing to ask about yet</h2>
        <p className="text-sm leading-relaxed text-ink-2">
          The interview works on your verified resume bullets that have no number, a vague verb or no result. None of your
          verified bullets reads that way, or none is verified yet.
        </p>
        <p className="text-sm">
          <Link href="/profile">Review and verify your facts</Link>, then come back.
        </p>
      </section>
    );
  }
  return (
    <section aria-labelledby="intro-h" className="flex flex-col gap-4 rounded-xl border border-line bg-white p-5 sm:p-6">
      <div className="flex flex-col gap-1.5">
        <h2 id="intro-h" className="font-display text-xl font-semibold">
          {preview.length === 1 ? "1 bullet could say more" : `${preview.length} bullets could say more`}
        </h2>
        <p className="text-sm leading-relaxed text-muted">
          {none
            ? "For each one you write a clearer version in your own words. "
            : "For each one you answer a few questions: what you did, how big it was, what changed. Say “I don't know” whenever you are not sure. "}
          A rewrite is a new fact that replaces the old bullet only when you verify it. Your answers are kept as its evidence.
        </p>
      </div>
      <ol className="flex list-decimal flex-col gap-2 pl-5 text-[15px] leading-normal">
        {preview.map((f) => (
          <li key={f.id}>
            {f.text}
            <span className="ml-2 text-[13px] text-subtle">({weaknesses(f).join(", ")})</span>
          </li>
        ))}
      </ol>
      <ErrorNote>{error}</ErrorNote>
      <div>
        <Button variant="primary" onClick={onStart} disabled={busy}>
          {busy ? "Starting…" : "Start interview"}
        </Button>
      </div>
    </section>
  );
}

function ProposalCard({
  proposal: p,
  original,
  answers,
  writeOwn,
  note,
  busy,
  headingRef,
  onAccept,
  onKeep,
}: {
  proposal: InterviewProposal;
  original: Fact | undefined;
  answers: string[];
  writeOwn: boolean;
  note?: string;
  busy: boolean;
  headingRef?: React.Ref<HTMLHeadingElement>;
  onAccept: (edited?: string) => void;
  onKeep: () => void;
}) {
  const [editing, setEditing] = useState(writeOwn);
  const [text, setText] = useState(p.text);
  const [editError, setEditError] = useState<string | null>(null);
  const decided = p.status !== "pending";
  const today = formatDate(new Date().toISOString());

  function saveEdit(e: FormEvent) {
    e.preventDefault();
    const t = text.trim();
    if (!t) {
      setEditError("Write the bullet, or keep the original.");
      return;
    }
    if (t.length > 1000) {
      setEditError("Keep the bullet under 1,000 characters.");
      return;
    }
    const backing = [p.evidence_quote, ...answers, original?.text ?? ""].join("\n");
    const extra = unbackedNumbers(t, backing);
    if (extra.length > 0) {
      setEditError(
        `${extra.join(", ")} ${extra.length === 1 ? "is" : "are"} not in your answers. Add a number only by saying it in the conversation, so it is on the record.`,
      );
      return;
    }
    setEditError(null);
    onAccept(t);
  }

  return (
    <section aria-labelledby={`proposal-h-${p.n}`} className="flex flex-col gap-3 rounded-xl border border-teal-line bg-white p-5">
      <h2 id={`proposal-h-${p.n}`} ref={headingRef} tabIndex={-1} className="text-base font-semibold focus:outline-none">
        {writeOwn ? "Write your new bullet" : "Proposed rewrite"}
      </h2>
      <div className="flex flex-col gap-1">
        <p className="text-xs font-semibold tracking-wide text-subtle uppercase">Before</p>
        <p className="text-[15px] text-ink-2">{original?.text ?? "A bullet from your profile"}</p>
      </div>
      <div className="flex flex-col gap-1">
        <p className="text-xs font-semibold tracking-wide text-teal-dark uppercase">After</p>
        {editing ? (
          <form onSubmit={saveEdit} className="flex flex-col gap-2">
            <label htmlFor={`edit-${p.n}`} className="sr-only">
              {writeOwn ? "Your new bullet" : "Edit the new bullet"}
            </label>
            <TextArea
              id={`edit-${p.n}`}
              rows={4}
              value={text}
              onChange={(e) => setText(e.target.value)}
              aria-describedby={`edit-hint-${p.n}`}
              autoFocus={!writeOwn}
            />
            <p id={`edit-hint-${p.n}`} className="text-[13px] text-subtle">
              {writeOwn
                ? (note ?? "Write the new bullet in your own words, using only what you said above. No number or tool you did not mention.")
                : "Keep to what you said: no stronger verb, no bigger scope, no number you did not give."}
            </p>
            {editError && <ErrorNote>{editError}</ErrorNote>}
            <div className="flex flex-wrap gap-2">
              <Button type="submit" variant="primary" disabled={busy}>
                Save and verify
              </Button>
              {writeOwn ? (
                <Button onClick={onKeep} disabled={busy}>
                  Keep original
                </Button>
              ) : (
                <Button
                  onClick={() => {
                    setEditing(false);
                    setText(p.text);
                    setEditError(null);
                  }}
                  disabled={busy}
                >
                  Cancel
                </Button>
              )}
            </div>
          </form>
        ) : (
          <p className="text-[15px] font-medium text-ink">{p.text}</p>
        )}
      </div>
      <div className="rounded-lg bg-teal-wash px-3 py-2.5 text-[13px] leading-normal text-ink-2">
        <p className="font-semibold text-teal-dark">Evidence: your words, {today}</p>
        <q className="italic">{p.evidence_quote}</q>
      </div>
      {(p.metrics.length > 0 || p.skills.length > 0) && (
        <p className="text-[13px] text-ink-2">
          {p.metrics.length > 0 && <>Numbers from your answer: {p.metrics.map(formatMetric).join(", ")}. </>}
          {p.skills.length > 0 && <>Skills: {p.skills.join(", ")}.</>}
        </p>
      )}
      {p.metrics.length === 0 && !writeOwn && (
        <p className="rounded-lg border border-amber-line bg-amber-wash px-3 py-2 text-[13px] text-amber-ink">
          No number added: you didn&apos;t give one.
        </p>
      )}
      {decided ? (
        <StatusText>{p.status === "accepted" ? "Accepted." : "Kept the original."}</StatusText>
      ) : (
        !editing && (
          <div className="flex flex-wrap gap-2">
            <Button variant="primary" onClick={() => onAccept()} disabled={busy}>
              Accept and verify
            </Button>
            <Button onClick={() => setEditing(true)} disabled={busy}>
              Edit
            </Button>
            <Button onClick={onKeep} disabled={busy}>
              Keep original
            </Button>
          </div>
        )
      )}
    </section>
  );
}
