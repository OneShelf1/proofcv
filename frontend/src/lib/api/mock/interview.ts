/**
 * MOCK-mode interview engine. Scripted stand-in for the server's interview (backend/app/interview): three steps
 * per bullet (action, scale, result), one open question at a time, never a suggested number. With claude/ollama
 * the proposal is built only from the candidate's own answer, kept verbatim as its evidence_quote, so a number
 * the candidate did not type never appears. With AI_PROVIDER=none the questions are the server's fixed ones and
 * the proposal is the candidate's answers joined; the page then asks them to write the bullet themselves (the
 * real server marks such turns `write_own_text`; the mock keeps to the contract's fields, the page uses
 * `ai_provider` from /app/meta).
 */
import type { AppMeta, Fact, InterviewAnswer, InterviewProposal, InterviewSessionExport, InterviewTurn, Metric } from "../types";
import { mentionsSkill, numbersIn } from "../../facts";
import { pickWeakest } from "../../interview";

export type MockInterview = {
  id: string;
  createdAt: string;
  provider: AppMeta["ai_provider"];
  queue: string[];
  pos: number;
  /** Index of the next scripted question for the current fact. */
  step: number;
  /** Text answers about the current fact. */
  answers: string[];
  turnNumber: number;
  proposals: (InterviewProposal & { target: string })[];
  finished: boolean;
  turns: InterviewTurn[];
  log: InterviewAnswer[];
};

const AI_QUESTIONS = [
  "What part of this did you do yourself?",
  "How big was it? For example, how many users, requests, records or people did it involve? Say so if you don't know.",
  "What changed once it was done?",
];
/** The server's fixed questions for AI_PROVIDER=none (backend/app/interview/engine.py SCRIPTED_QUESTIONS). */
const NONE_QUESTIONS = ["What did you personally do?", "How big was it: users, volume, team size, money?", "What changed because of it?"];
const QUOTE_JOIN = " … ";

export function startInterview(id: string, at: string, provider: AppMeta["ai_provider"], queue: string[]): MockInterview {
  return {
    id,
    createdAt: at,
    provider,
    queue,
    pos: 0,
    step: 0,
    answers: [],
    turnNumber: 0,
    proposals: [],
    finished: false,
    turns: [],
    log: [],
  };
}

/** The fact ids a new session asks about: the given ones, or the 5 weakest verified bullets. */
export function chooseQueue(facts: Fact[], requested: string[] | undefined): { ok: true; ids: string[] } | { ok: false; missing: string } {
  if (requested) {
    for (const id of requested) {
      const f = facts.find((x) => x.id === id);
      if (!f || f.status !== "verified" || f.type !== "bullet") return { ok: false, missing: id };
    }
    return { ok: true, ids: requested };
  }
  return { ok: true, ids: pickWeakest(facts).map((f) => f.id) };
}

function push(s: MockInterview, turn: Omit<InterviewTurn, "turn_number">): InterviewTurn {
  s.turnNumber += 1;
  const t = { turn_number: s.turnNumber, ...turn } as InterviewTurn;
  s.turns.push(t);
  return t;
}

function question(s: MockInterview, ack = ""): InterviewTurn {
  if (s.pos >= s.queue.length) {
    s.finished = true;
    return push(s, { kind: "done" });
  }
  const q = (s.provider === "none" ? NONE_QUESTIONS : AI_QUESTIONS)[s.step];
  return push(s, { kind: "question", question: `${ack}${q}`, target_fact_id: s.queue[s.pos] });
}

function nextFact(s: MockInterview, ack = ""): InterviewTurn {
  s.pos += 1;
  s.step = 0;
  s.answers = [];
  return question(s, ack);
}

export function firstTurn(s: MockInterview): InterviewTurn {
  return question(s);
}

function asSentence(answer: string): string {
  const t = answer.trim().replace(/\s+/g, " ");
  return /[.!?]$/.test(t) ? t : `${t}.`;
}

/** "I wrote the parsers" -> "Wrote the parsers". Keeps the candidate's own verb and every word after it. */
function asBullet(answer: string): string {
  let t = answer.trim().replace(/\s+/g, " ");
  t = t.replace(/^(i|we)\s+(personally\s+|mostly\s+|mainly\s+|also\s+)?/i, "");
  t = t.replace(/^(was|were)\s+/i, "");
  t = t.charAt(0).toUpperCase() + t.slice(1);
  return /[.!?]$/.test(t) ? t : `${t}.`;
}

/** Numbers stated in the quote, each with the word after it as the unit. */
function metricsIn(quote: string): Metric[] {
  const out: Metric[] = [];
  for (const m of quote.matchAll(/(\d[\d,]*(?:\.\d+)?)\s*(%|[A-Za-z]+(?:\s+(?:a|per)\s+[A-Za-z]+)?)?/g)) {
    const value = Number(m[1].replace(/,/g, ""));
    if (!Number.isFinite(value)) continue;
    const unit = m[2] === "%" ? "percent" : (m[2] ?? "count").toLowerCase();
    out.push({ value, unit });
  }
  return out;
}

function propose(s: MockInterview, facts: Fact[]): InterviewTurn {
  const target = s.queue[s.pos];
  const original = facts.find((f) => f.id === target);
  // The answer with a number in it if there is one, otherwise the longest: it becomes the evidence, verbatim.
  const quote =
    s.answers.find((a) => numbersIn(a).length > 0) ?? [...s.answers].sort((a, b) => b.length - a.length)[0];
  let text: string;
  let evidence = quote.trim();
  if (s.provider === "none") {
    // Code cannot write a bullet: it joins the answers; the candidate rewrites them on the page.
    text = s.answers.map((a) => asSentence(a)).join(" ");
    evidence = s.answers.map((a) => a.trim()).join(QUOTE_JOIN);
  } else {
    // A vague bullet keeps its own opening ("Helped build X"), so its verb stays as weak as it was, and gains
    // what the candidate said. Any other bullet is replaced by the candidate's own sentence.
    const opening = original?.text.split(/[(;:]/)[0].trim().replace(/[.,]$/, "") ?? "";
    const own = asBullet(quote);
    const keepOpening = /^(helped|worked on|involved in|responsible for|took part|assisted)/i.test(opening) && numbersIn(opening).length === 0;
    text = keepOpening ? `${opening}; ${own.charAt(0).toLowerCase()}${own.slice(1)}` : own;
  }
  const verifiedSkills = Array.from(
    new Set(facts.filter((f) => f.status === "verified" && f.type === "skill").flatMap((f) => f.skills)),
  );
  const proposal: InterviewProposal & { target: string } = {
    n: s.proposals.length,
    status: "pending",
    replaces_fact_id: target,
    text,
    // As on the server, a code-built (none) proposal carries no structured numbers or skills.
    metrics: s.provider === "none" ? [] : metricsIn(quote),
    skills: s.provider === "none" ? [] : verifiedSkills.filter((k) => mentionsSkill(quote, k)),
    evidence_quote: evidence,
    target,
  };
  s.proposals.push(proposal);
  s.step = AI_QUESTIONS.length;
  return push(s, { kind: "proposal", target_fact_id: target, proposals: [publicProposal(proposal)] });
}

export function publicProposal(p: InterviewProposal & { target?: string }): InterviewProposal {
  return {
    n: p.n,
    status: p.status,
    replaces_fact_id: p.replaces_fact_id,
    text: p.text,
    metrics: p.metrics,
    skills: p.skills,
    evidence_quote: p.evidence_quote,
  };
}

/** One answer: exactly one of text, dont_know or skip (checked by the caller). */
export function answerTurn(s: MockInterview, a: InterviewAnswer, facts: Fact[]): InterviewTurn {
  s.log.push(a);
  if ("skip" in a) return nextFact(s);
  const onProposal = s.step >= AI_QUESTIONS.length;
  if ("dont_know" in a) {
    if (onProposal) return nextFact(s, "That's fine, I'll keep that bullet as it is. ");
    const wasNumberQuestion = s.step === 1;
    s.step += 1;
    if (s.step < AI_QUESTIONS.length) {
      return question(s, wasNumberQuestion ? "That's fine, I'll leave the number out. " : "That's fine. ");
    }
    return s.answers.length > 0 ? propose(s, facts) : nextFact(s, "That's fine, I'll keep that bullet as it is. ");
  }
  // A new answer after a proposal replaces the earlier ones: the next proposal rests on it alone.
  s.answers = onProposal ? [a.text] : [...s.answers, a.text];
  if (onProposal) return propose(s, facts);
  s.step += 1;
  return s.step < AI_QUESTIONS.length ? question(s) : propose(s, facts);
}

export function exportSession(s: MockInterview): InterviewSessionExport {
  return { session_id: s.id, created_at: s.createdAt, turns: s.turns, answers: s.log };
}
