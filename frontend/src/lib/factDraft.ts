/** The fact form's draft and its conversion to API fields. Pure: no React, so it can be unit-tested. */
import type { Fact, FactCreate, Metric } from "./api/types";

export type FactDraft = Required<Omit<FactCreate, "metrics" | "evidence_quote">> & {
  metrics: { value: string; unit: string }[];
  evidence: string;
};

export function draftFrom(f?: Fact): FactDraft {
  return {
    type: f?.type ?? "bullet",
    text: f?.text ?? "",
    organization: f?.organization ?? "",
    title: f?.title ?? "",
    start_date: f?.start_date ?? "",
    end_date: f?.end_date ?? "",
    skills: f?.skills ?? [],
    visibility: f?.visibility ?? "resume",
    metrics: (f?.metrics ?? []).map((m) => ({ value: String(m.value), unit: m.unit })),
    evidence: "",
  };
}

const MONTH = /^\d{4}-(0[1-9]|1[0-2])$/;
/** A plain decimal as typed, with optional thousands commas: "300", "1,20,000", "4.5". Not "1e3" or "0x10". */
const PLAIN_NUMBER = /^-?\d[\d,]*(\.\d+)?$/;

/** Turns the form draft into API fields, or returns a message for the first problem. */
export function toPayload(d: FactDraft): { ok: true; body: FactCreate } | { ok: false; error: string } {
  const text = d.text.trim();
  if (!text) return { ok: false, error: "Write the fact in your own words." };
  if (text.length > 1000) return { ok: false, error: "Keep the fact under 1,000 characters." };
  for (const [label, v] of [
    ["Start", d.start_date],
    ["End", d.end_date],
  ] as const) {
    if (v && !MONTH.test(v)) return { ok: false, error: `${label} month must look like 2023-03.` };
  }
  const metrics: Metric[] = [];
  for (const m of d.metrics) {
    const raw = m.value.trim();
    const unit = m.unit.trim();
    if (!raw && !unit) continue;
    // An empty value must never become 0: the candidate did not type that number.
    if (!raw || !unit) return { ok: false, error: "Each number needs a value and a unit, for example 300 and ms." };
    if (!PLAIN_NUMBER.test(raw)) return { ok: false, error: `“${raw}” is not a plain number. Write it as digits, for example 300 or 4.5.` };
    const value = Number(raw.replace(/,/g, ""));
    if (!Number.isFinite(value)) return { ok: false, error: `“${raw}” is not a plain number.` };
    metrics.push({ value, unit });
  }
  const evidence = d.evidence.trim();
  if (evidence.length > 1000) return { ok: false, error: "Keep the evidence under 1,000 characters." };
  return {
    ok: true,
    body: {
      type: d.type,
      text,
      organization: d.organization?.trim() || null,
      title: d.title?.trim() || null,
      start_date: d.start_date || null,
      end_date: d.end_date || null,
      metrics,
      skills: d.skills.map((s) => s.trim()).filter(Boolean),
      visibility: d.visibility,
      ...(evidence ? { evidence_quote: evidence } : {}),
    },
  };
}
