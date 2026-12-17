/**
 * Pure helpers for the interview page (no React, so they are unit-tested in tests/interview.test.mjs).
 * The server picks the bullets and checks every proposal; these only display and guard what the candidate types.
 */
import type { Fact, InterviewTurnIn, Metric } from "./api/types";
import { mentionsNumber, mentionsSkill, numbersIn } from "./facts";

export const QUEUE_SIZE = 5;

const VAGUE_VERB = /^(worked on|work on|working on|involved in|was involved|responsible for|helped|handled|took part|participated|assisted|supported|testing|code reviews|knowledge of|uses?\b|exposure to)/i;
const RESULT_WORD = /\b(cut|reduced|increased|improved|saved|grew|raised|lowered|from .+ to|faster|fewer|more than|less than|down|up)\b/i;

/** Why a verified bullet reads as vague: no number, a vague verb, no result. Empty when it is specific. */
export function weaknesses(f: Pick<Fact, "text" | "metrics">): string[] {
  const text = f.text.trim();
  const out: string[] = [];
  if (f.metrics.length === 0 && numbersIn(text).length === 0) out.push("no number");
  if (VAGUE_VERB.test(text)) out.push("vague verb");
  if (!RESULT_WORD.test(text)) out.push("no result");
  return out;
}

/**
 * The candidate's vaguest verified resume bullets, weakest first (ties keep profile order). Mirrors the server's
 * pick: it is what the page shows before a session starts, and the ids it sends with `POST /app/interview/sessions`.
 */
export function pickWeakest(facts: Fact[], n = QUEUE_SIZE): Fact[] {
  return facts
    .filter((f) => f.type === "bullet" && f.status === "verified" && f.visibility === "resume")
    .map((f, i) => ({ f, i, score: weaknesses(f).length + (f.text.split(/\s+/).length < 8 ? 0.5 : 0) }))
    .filter((x) => x.score >= 1)
    .sort((a, b) => b.score - a.score || a.i - b.i)
    .slice(0, n)
    .map((x) => x.f);
}

export type QueueItem = { id: string; text: string; state: "done" | "now" | "next" };

/**
 * The bullets queue as shown beside the conversation. `planned` is what the page expected to ask about;
 * `asked` is every target the server actually sent, in order. A target the server chose that was not planned is
 * added, so the queue always matches the conversation.
 */
export function buildQueue(planned: Fact[], asked: string[], current: string | null, finished: boolean, lookup: Map<string, Fact>): QueueItem[] {
  const order: string[] = [];
  for (const id of [...asked, ...planned.map((f) => f.id)]) if (!order.includes(id)) order.push(id);
  return order.map((id) => {
    const text = lookup.get(id)?.text ?? planned.find((f) => f.id === id)?.text ?? "A bullet from your profile";
    const state: QueueItem["state"] =
      !finished && id === current ? "now" : asked.includes(id) && (finished || id !== current) ? "done" : "next";
    return { id, text, state };
  });
}

/** "Bullet n of m" for a turn: the server's progress when it sends one, otherwise the queue position. */
export function progressOf(turn: InterviewTurnIn | null, queue: QueueItem[]): { n: number; total: number } {
  const total = Math.max(turn?.progress?.total ?? 0, queue.length);
  // The server's index is 1-based.
  if (turn?.progress) return { n: Math.min(Math.max(turn.progress.index, 1), Math.max(total, 1)), total };
  const at = queue.findIndex((q) => q.state === "now");
  if (at >= 0) return { n: at + 1, total };
  return { n: queue.filter((q) => q.state === "done").length, total };
}

/**
 * Numbers the candidate typed into an edited bullet that are in neither their answers nor the original
 * bullet. Those are blocked: a number goes on the record only through the conversation, as their own words.
 */
export function unbackedNumbers(edited: string, backing: string): string[] {
  const out: string[] = [];
  // Each written number on its own: "20k" is backed by "20,000" (numbersIn reads both as 20000).
  for (const m of edited.matchAll(/\d[\d,]*(?:\.\d+)?\s*(?:k|lakhs?|crores?|cr|million|mn)?\b/gi)) {
    const written = m[0].trim();
    const values = numbersIn(written);
    if (values.length > 0 && !values.some((v) => mentionsNumber(backing, v)) && !out.includes(written)) out.push(written);
  }
  return out;
}

/** After an edit, keep only the numbers and skills still in the candidate's words. */
export function keepMentioned(text: string, metrics: Metric[], skills: string[]): { metrics: Metric[]; skills: string[] } {
  return {
    metrics: metrics.filter((m) => mentionsNumber(text, m.value)),
    skills: skills.filter((s) => mentionsSkill(text, s)),
  };
}

/** The API calls a proposal decision needs (the real client or a test fake). */
export type DecisionApi = {
  acceptProposal: (sessionId: string, n: number) => Promise<{ fact: Fact | null }>;
  rejectProposal: (sessionId: string, n: number) => Promise<unknown>;
  createFact: (body: {
    type: Fact["type"];
    text: string;
    organization: string | null;
    title: string | null;
    start_date: string | null;
    end_date: string | null;
    metrics: Metric[];
    skills: string[];
    evidence_quote: string;
  }) => Promise<Fact>;
  verifyFact: (id: string) => Promise<Fact>;
  rejectFact: (id: string) => Promise<Fact>;
};

/**
 * Where a decision stopped when a call failed, so the page can say exactly what is on the profile:
 * `none` nothing changed; `unverified` the new fact exists but is not verified; `verified` the new fact is verified
 * (the old bullet may still be verified too, or the proposal still open).
 */
export class DecisionError extends Error {
  readonly saved: "none" | "unverified" | "verified";
  readonly fact: Fact | null;
  constructor(cause: unknown, saved: "none" | "unverified" | "verified", fact: Fact | null) {
    super(cause instanceof Error ? cause.message : String(cause), { cause });
    this.saved = saved;
    this.fact = fact;
  }
}

type ProposalLike = { n: number; text: string; metrics: Metric[]; skills: string[]; evidence_quote: string };

/**
 * Accept a proposal as shown, or save the candidate's own version of it, and verify the result.
 *
 * The interview service verifies the fact on accept (and rejects the old bullet in the same step), so text the
 * candidate changed never goes through accept: the unapproved proposal would be verified, and would stay verified
 * if a later edit failed. Their own version is added as a new unverified fact, verified, and only then is the old
 * bullet rejected and the proposal closed. A failure before the verify leaves the old bullet untouched.
 */
export async function decideProposal(
  api: DecisionApi,
  args: { sessionId: string; proposal: ProposalLike; edited?: string; original?: Fact; answers: string[]; today: string },
): Promise<{ fact: Fact; own: boolean }> {
  const { sessionId, proposal: p, original } = args;
  const edited = args.edited?.trim();
  if (edited === undefined || edited === p.text.trim()) {
    let fact: Fact | null = null;
    try {
      fact = (await api.acceptProposal(sessionId, p.n)).fact;
      if (!fact) throw new Error("The server accepted the proposal but returned no fact.");
      // A contract-strict server leaves it unverified until this call.
      if (fact.status !== "verified") fact = await api.verifyFact(fact.id);
      return { fact, own: false };
    } catch (err) {
      throw new DecisionError(err, !fact ? "none" : fact.status === "verified" ? "verified" : "unverified", fact);
    }
  }
  const keep = keepMentioned(edited, p.metrics, p.skills);
  const said = args.answers.join(" / ") || p.evidence_quote;
  let fact: Fact | null = null;
  let verified = false;
  try {
    fact = await api.createFact({
      type: original?.type ?? "bullet",
      text: edited,
      organization: original?.organization ?? null,
      title: original?.title ?? null,
      start_date: original?.start_date ?? null,
      end_date: original?.end_date ?? null,
      metrics: keep.metrics,
      skills: keep.skills,
      evidence_quote: `stated in interview on ${args.today}: ${said}`.slice(0, 1000),
    });
    fact = await api.verifyFact(fact.id);
    verified = true;
    if (original && original.status !== "rejected") await api.rejectFact(original.id);
    // Close the proposal without turning its unapproved text into a fact.
    await api.rejectProposal(sessionId, p.n);
    return { fact, own: true };
  } catch (err) {
    throw new DecisionError(err, !fact ? "none" : verified ? "verified" : "unverified", fact);
  }
}
