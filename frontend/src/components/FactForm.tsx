"use client";

import { useId, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/Button";
import { ErrorNote } from "@/components/ui/Feedback";
import { Field, Select, TextArea, TextInput } from "@/components/ui/Field";
import { FACT_TYPES, type FactCreate, type FactType, type FactVisibility } from "@/lib/api/types";
import { TYPE_LABEL } from "@/lib/facts";
import { toPayload, type FactDraft } from "@/lib/factDraft";

export { draftFrom, toPayload, type FactDraft } from "@/lib/factDraft";

export function FactForm({
  initial,
  submitLabel,
  busy,
  error,
  onSubmit,
  onCancel,
  idPrefix,
  withEvidence = false,
}: {
  initial: FactDraft;
  submitLabel: string;
  busy: boolean;
  error: string | null;
  onSubmit: (body: FactCreate) => void;
  onCancel?: () => void;
  idPrefix?: string;
  /** Show the optional evidence box (new facts only: an edit keeps the original evidence). */
  withEvidence?: boolean;
}) {
  const [d, setD] = useState<FactDraft>(initial);
  const [skillsText, setSkillsText] = useState(initial.skills.join(", "));
  const [localError, setLocalError] = useState<string | null>(null);
  const uid = useId();
  const pfx = idPrefix ?? uid;

  function set<K extends keyof FactDraft>(k: K, v: FactDraft[K]) {
    setD((prev) => ({ ...prev, [k]: v }));
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    const res = toPayload({ ...d, skills: skillsText.split(","), evidence: withEvidence ? d.evidence : "" });
    if (!res.ok) {
      setLocalError(res.error);
      return;
    }
    setLocalError(null);
    onSubmit(res.body);
  }

  return (
    <form onSubmit={submit} className="flex flex-col gap-4" noValidate>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Type">
          <Select value={d.type} onChange={(e) => set("type", e.target.value as FactType)}>
            {FACT_TYPES.map((t) => (
              <option key={t} value={t}>
                {TYPE_LABEL[t]}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Where it can appear">
          <Select value={d.visibility} onChange={(e) => set("visibility", e.target.value as FactVisibility)}>
            <option value="resume">On resumes, once verified</option>
            <option value="private">Private: never on a resume</option>
          </Select>
        </Field>
      </div>
      <Field label="The fact, in your own words" hint="Keep verbs and numbers as they really were: “helped build” stays “helped build”.">
        <TextArea rows={3} required maxLength={1000} value={d.text} onChange={(e) => set("text", e.target.value)} />
      </Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Organization (optional)">
          <TextInput value={d.organization ?? ""} maxLength={200} onChange={(e) => set("organization", e.target.value)} />
        </Field>
        <Field label="Title (optional)">
          <TextInput value={d.title ?? ""} maxLength={200} onChange={(e) => set("title", e.target.value)} />
        </Field>
        <Field label="Start month (optional)" hint="YYYY-MM">
          <TextInput
            type="month"
            placeholder="2023-03"
            value={d.start_date ?? ""}
            onChange={(e) => set("start_date", e.target.value)}
          />
        </Field>
        <Field label="End month (optional)" hint="Leave empty if it is ongoing.">
          <TextInput type="month" placeholder="2024-06" value={d.end_date ?? ""} onChange={(e) => set("end_date", e.target.value)} />
        </Field>
      </div>
      {withEvidence && (
        <Field
          label="What backs this (optional)"
          hint="In your own words: where and when it happened, or the certificate or result that shows it. No phone numbers, emails or links. Saved as the fact's evidence; left empty it is saved as “entered by candidate”."
        >
          <TextArea rows={2} maxLength={1000} value={d.evidence} onChange={(e) => set("evidence", e.target.value)} />
        </Field>
      )}
      <Field label="Skills used (optional)" hint="Separate with commas.">
        <TextInput value={skillsText} onChange={(e) => setSkillsText(e.target.value)} />
      </Field>
      <fieldset className="flex flex-col gap-2">
        <legend className="mb-1.5 text-[13px] font-medium text-muted">Numbers in this fact (optional)</legend>
        {d.metrics.map((m, i) => (
          <div key={i} className="flex flex-wrap items-end gap-2">
            <Field label={`Value ${i + 1}`} className="w-28">
              <TextInput
                inputMode="decimal"
                id={`${pfx}-mv-${i}`}
                value={m.value}
                onChange={(e) => set("metrics", d.metrics.map((x, j) => (j === i ? { ...x, value: e.target.value } : x)))}
              />
            </Field>
            <Field label={`Unit ${i + 1}`} className="min-w-32 flex-1">
              <TextInput
                value={m.unit}
                placeholder="ms, users, %"
                onChange={(e) => set("metrics", d.metrics.map((x, j) => (j === i ? { ...x, unit: e.target.value } : x)))}
              />
            </Field>
            <Button size="sm" onClick={() => set("metrics", d.metrics.filter((_, j) => j !== i))}>
              Remove
            </Button>
          </div>
        ))}
        <Button size="sm" className="self-start" onClick={() => set("metrics", [...d.metrics, { value: "", unit: "" }])}>
          Add a number
        </Button>
      </fieldset>
      <ErrorNote>{localError ?? error}</ErrorNote>
      <div className="flex flex-wrap justify-end gap-2">
        {onCancel && <Button onClick={onCancel}>Cancel</Button>}
        <Button type="submit" variant="primary" disabled={busy}>
          {busy ? "Saving…" : submitLabel}
        </Button>
      </div>
    </form>
  );
}
