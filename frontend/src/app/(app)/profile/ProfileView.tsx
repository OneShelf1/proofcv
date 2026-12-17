"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useMeta } from "@/components/MetaProvider";
import { FactExtras } from "@/components/FactExtras";
import { FactForm, draftFrom } from "@/components/FactForm";
import { Button, buttonClass } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { ErrorNote, Loading, PageHeader } from "@/components/ui/Feedback";
import { Select } from "@/components/ui/Field";
import { api } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { FACT_TYPES, type Fact, type FactCreate, type FactStatus, type FactType, type Source } from "@/lib/api/types";
import {
  STATUS_LABEL,
  TYPE_LABEL,
  currentTitle,
  evidenceLabel,
  factExtras,
  factSubline,
  isVague,
  reviewHint,
} from "@/lib/facts";
import { formatDate } from "@/lib/format";

type Filter = "all" | FactStatus;
type Action = "verify" | "reject" | "restore";
const PAGE = 25;

function LockPill() {
  return (
    <div className="flex items-center gap-2 rounded-full border border-teal-line bg-teal-wash px-3 py-2 text-[13px] text-teal-dark">
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
        <rect x="4" y="10" width="16" height="11" rx="2" />
        <path d="M8 10V7a4 4 0 0 1 8 0v3" />
      </svg>
      Contact details encrypted, never sent to AI
    </div>
  );
}

function StatusChip({ status }: { status: FactStatus }) {
  const cls =
    status === "verified"
      ? "bg-teal-tint text-teal-dark"
      : status === "unverified"
        ? "bg-amber-chip text-amber-text"
        : "bg-rejected text-muted";
  return <span className={`inline-block rounded-full px-2.5 py-0.5 text-xs font-semibold ${cls}`}>{STATUS_LABEL[status]}</span>;
}

function FactActions({
  fact,
  busy,
  onAction,
  onEdit,
  first,
}: {
  fact: Fact;
  busy: boolean;
  onAction: (f: Fact, a: Action) => void;
  onEdit: (f: Fact) => void;
  first?: boolean;
}) {
  const label = fact.text.length > 60 ? `${fact.text.slice(0, 57)}…` : fact.text;
  if (fact.status === "rejected") {
    return (
      <div className="flex">
        <Button size="sm" disabled={busy} onClick={() => onAction(fact, "restore")} aria-label={`Restore: ${label}`}>
          Restore
        </Button>
      </div>
    );
  }
  return (
    <div className="flex flex-wrap gap-1.5">
      {fact.status === "unverified" && (
        <Button
          data-first-verify={first ? "" : undefined}
          size="sm"
          variant="primary"
          disabled={busy}
          onClick={() => onAction(fact, "verify")}
          aria-label={`Verify: ${label}`}
        >
          Verify
        </Button>
      )}
      <Button size="sm" disabled={busy} onClick={() => onEdit(fact)} aria-label={`Edit: ${label}`}>
        Edit
      </Button>
      <Button size="sm" disabled={busy} onClick={() => onAction(fact, "reject")} aria-label={`Reject: ${label}`}>
        Reject
      </Button>
    </div>
  );
}

export function ProfileView() {
  const { refresh: refreshMeta } = useMeta();
  const [facts, setFacts] = useState<Fact[] | null>(null);
  const [sources, setSources] = useState<Map<string, Source>>(new Map());
  const [name, setName] = useState<string | null>(null);
  const [city, setCity] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [announce, setAnnounce] = useState("");
  const [filter, setFilter] = useState<Filter>("all");
  const [type, setType] = useState<"all" | FactType>("all");
  const [pinned, setPinned] = useState<Set<string>>(new Set());
  const [pending, setPending] = useState<Set<string>>(new Set());
  const [shown, setShown] = useState(PAGE);
  const [editing, setEditing] = useState<Fact | null>(null);
  const [editBusy, setEditBusy] = useState(false);
  const [editError, setEditError] = useState<string | null>(null);
  const [addBusy, setAddBusy] = useState(false);
  const [addError, setAddError] = useState<string | null>(null);
  const [addKey, setAddKey] = useState(0);
  const focusFirstVerify = useRef(false);

  const [loadTick, setLoadTick] = useState(0);
  const load = useCallback(() => setLoadTick((t) => t + 1), []);

  useEffect(() => {
    // Runs on mount, on load(), and again whenever Next.js shows this page after a navigation,
    // so counts are fresh after other pages change facts.
    let cancelled = false;
    Promise.all([api.listFacts(), api.listFacts({ status: "rejected" }), api.listSources(), api.getContact()])
      .then(([active, rejected, srcs, contact]) => {
        if (cancelled) return;
        setFacts([...active.data, ...rejected.data]);
        setSources(new Map(srcs.data.map((s) => [s.id, s])));
        setName(contact.contact?.name ?? null);
        setCity(contact.contact?.city ?? null);
        setLoadError(null);
      })
      .catch((err) => {
        if (!cancelled) setLoadError(errorMessage(err));
      });
    return () => {
      cancelled = true;
    };
  }, [loadTick]);

  useEffect(() => {
    if (!focusFirstVerify.current) return;
    // The table and the card list both render; only one is displayed at a time.
    const target = Array.from(document.querySelectorAll<HTMLButtonElement>("[data-first-verify]")).find(
      (el) => el.offsetParent !== null,
    );
    if (target) {
      focusFirstVerify.current = false;
      target.focus();
      target.scrollIntoView({ block: "center" });
    }
  });

  // "Add a true fact" links (from a resume's gaps) land on the form once the facts have loaded.
  const loaded = facts !== null;
  useEffect(() => {
    if (!loaded || window.location.hash !== "#add-fact") return;
    const el = document.getElementById("add-fact");
    el?.scrollIntoView({ block: "start" });
    document.getElementById("add-h")?.focus({ preventScroll: true });
  }, [loaded]);

  const all = useMemo(() => facts ?? [], [facts]);
  const counts = useMemo(() => {
    const c = { all: all.length, unverified: 0, verified: 0, rejected: 0 };
    for (const f of all) c[f.status] += 1;
    return c;
  }, [all]);
  const vagueCount = useMemo(() => all.filter((f) => f.status === "unverified" && isVague(f, all)).length, [all]);

  const visible = useMemo(
    () =>
      all.filter(
        (f) =>
          pinned.has(f.id) ||
          ((filter === "all" || f.status === filter) && (type === "all" || f.type === type)),
      ),
    [all, filter, type, pinned],
  );

  function changeFilter(next: Filter) {
    setFilter(next);
    setPinned(new Set());
    setShown(PAGE);
  }

  function replace(fact: Fact) {
    setFacts((fs) => (fs ? fs.map((f) => (f.id === fact.id ? fact : f)) : fs));
  }

  async function act(fact: Fact, action: Action) {
    setActionError(null);
    const at = new Date().toISOString();
    const optimistic: Fact =
      action === "verify"
        ? { ...fact, status: "verified", verified_at: at }
        : action === "reject"
          ? { ...fact, status: "rejected", verified_at: null }
          : { ...fact, status: "unverified" };
    setPinned((p) => new Set(p).add(fact.id));
    setPending((p) => new Set(p).add(fact.id));
    replace(optimistic);
    try {
      const saved =
        action === "verify"
          ? await api.verifyFact(fact.id)
          : action === "reject"
            ? await api.rejectFact(fact.id)
            : await api.restoreFact(fact.id);
      replace(saved);
      setAnnounce(
        `${action === "verify" ? "Verified" : action === "reject" ? "Rejected" : "Restored"}: ${fact.text.slice(0, 80)}`,
      );
      refreshMeta();
      if (action === "verify" && saved.replaces_fact_id) load();
    } catch (err) {
      replace(fact);
      setActionError(errorMessage(err));
    } finally {
      setPending((p) => {
        const n = new Set(p);
        n.delete(fact.id);
        return n;
      });
    }
  }

  async function saveEdit(body: FactCreate) {
    if (!editing) return;
    setEditBusy(true);
    setEditError(null);
    const before = editing;
    replace({ ...before, ...body } as Fact);
    try {
      const saved = await api.updateFact(before.id, body);
      replace(saved);
      setEditing(null);
      setAnnounce("Fact saved.");
      refreshMeta();
    } catch (err) {
      replace(before);
      setEditError(errorMessage(err));
    } finally {
      setEditBusy(false);
    }
  }

  async function addFact(body: FactCreate) {
    setAddBusy(true);
    setAddError(null);
    try {
      const created = await api.createFact(body);
      setFacts((fs) => [created, ...(fs ?? [])]);
      setPinned((p) => new Set(p).add(created.id));
      setAddKey((k) => k + 1);
      setAnnounce("Fact added. It stays off every resume until you verify it.");
    } catch (err) {
      setAddError(errorMessage(err));
    } finally {
      setAddBusy(false);
    }
  }

  function reviewNext() {
    changeFilter("unverified");
    setType("all");
    focusFirstVerify.current = true;
  }

  const title = currentTitle(all);
  const lead = [name, title, city].filter(Boolean).join(" · ") || "Your facts, each with the words it came from.";
  const page = visible.slice(0, shown);
  const firstUnverifiedId = page.find((f) => f.status === "unverified")?.id;

  const pills: { key: Filter; label: string; n: number }[] = [
    { key: "all", label: "All", n: counts.all },
    { key: "unverified", label: "To review", n: counts.unverified },
    { key: "verified", label: "Verified", n: counts.verified },
    { key: "rejected", label: "Rejected", n: counts.rejected },
  ];

  return (
    <>
      <PageHeader title="Your profile" lead={lead} aside={<LockPill />} />
      <p className="sr-only" role="status" aria-live="polite">
        {announce}
      </p>

      {loadError && (
        <div className="flex flex-col items-start gap-3">
          <ErrorNote>{loadError}</ErrorNote>
          <Button
            onClick={() => {
              setLoadError(null);
              load();
            }}
          >
            Try again
          </Button>
        </div>
      )}
      {!facts && !loadError && <Loading label="Loading your facts…" />}

      {facts && (
        <>
          <section aria-label="Fact counts" className="grid grid-cols-2 gap-3 sm:gap-4 lg:grid-cols-4">
            {[
              { label: "All facts", n: counts.all, cls: "" },
              { label: "Verified", n: counts.verified, cls: "text-teal" },
              { label: "To review", n: counts.unverified, cls: "text-amber" },
              { label: "Rejected", n: counts.rejected, cls: "text-subtle" },
            ].map((c) => (
              <div key={c.label} className="rounded-xl border border-line bg-white px-5 py-4">
                <div className="text-[13px] text-muted">{c.label}</div>
                <div className={`mt-1 font-display text-[30px] leading-tight font-semibold ${c.cls}`}>{c.n}</div>
              </div>
            ))}
          </section>

          {counts.all === 0 ? (
            <section className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-line bg-white px-5 py-4">
              <p className="flex-1 basis-[420px] text-[15px] leading-normal text-ink-2">
                No facts yet. Import an old resume, your LinkedIn export, GitHub or a brain dump, or add a fact yourself below.
              </p>
              <Link href="/import" className={buttonClass("primary", "md", "text-white no-underline hover:text-white")}>
                Import your history
              </Link>
            </section>
          ) : counts.unverified > 0 ? (
            <section className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-amber-line bg-amber-wash px-5 py-4">
              <p className="flex-1 basis-[420px] text-[15px] leading-normal text-amber-ink">
                {counts.unverified} {counts.unverified === 1 ? "fact" : "facts"} from your imports {counts.unverified === 1 ? "is" : "are"} waiting
                for you. <strong>Unverified facts never appear on a resume.</strong>
                {vagueCount > 0 &&
                  ` ${vagueCount} of them ${vagueCount === 1 ? "is" : "are"} vague: once verified, the interview can make ${vagueCount === 1 ? "it" : "them"} specific.`}
              </p>
              <div className="flex flex-wrap gap-2.5">
                <Link href="/interview" className={buttonClass("primary", "md", "text-white no-underline hover:text-white")}>
                  Start interview
                </Link>
                <Button onClick={reviewNext}>Review next</Button>
              </div>
            </section>
          ) : null}

          <ErrorNote>{actionError}</ErrorNote>

          <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Filter by status">
            {pills.map((p) => (
              <button
                key={p.key}
                type="button"
                aria-pressed={filter === p.key}
                onClick={() => changeFilter(p.key)}
                className={`min-h-11 rounded-full border px-3.5 text-sm font-medium ${
                  filter === p.key ? "border-ink bg-ink text-white" : "border-control bg-white text-ink hover:bg-head"
                }`}
              >
                {p.label} {p.n}
              </button>
            ))}
            <label className="ml-auto flex items-center gap-2 text-sm text-muted">
              Type
              <Select
                className="w-auto min-w-36"
                value={type}
                onChange={(e) => {
                  setType(e.target.value as "all" | FactType);
                  setPinned(new Set());
                  setShown(PAGE);
                }}
              >
                <option value="all">All types</option>
                {FACT_TYPES.map((t) => (
                  <option key={t} value={t}>
                    {TYPE_LABEL[t]}
                  </option>
                ))}
              </Select>
            </label>
          </div>

          {page.length === 0 ? (
            <p className="rounded-xl border border-line bg-white px-5 py-6 text-sm text-muted">No facts match this filter.</p>
          ) : (
            <>
              {/* Wide screens: the mock's table. */}
              <div className="hidden overflow-x-auto rounded-xl border border-line bg-white xl:block">
                <table className="w-full table-fixed border-separate border-spacing-0 text-sm leading-[1.45]">
                  <caption className="sr-only">Your facts, with the source and exact words each came from</caption>
                  <thead>
                    <tr className="text-left">
                      {[
                        ["Fact", "w-[29%]"],
                        ["Type", "w-[8%]"],
                        ["Evidence", "w-[27%]"],
                        ["Status", "w-[13%]"],
                        ["Action", "w-[23%]"],
                      ].map(([h, w]) => (
                        <th
                          key={h}
                          scope="col"
                          className={`${w} border-b border-line bg-head px-4 py-3 text-xs font-semibold tracking-[.04em] text-muted uppercase`}
                        >
                          {h}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {page.map((f, i) => {
                      const hint = reviewHint(f, all);
                      const sub = factSubline(f, all);
                      const last = i === page.length - 1 ? "" : "border-b border-line";
                      const td = `${last} px-4 py-3.5 align-top`;
                      return (
                        <tr key={f.id}>
                          <td className={td}>
                            <div className={f.status === "rejected" ? "font-medium text-subtle line-through" : "font-medium"}>{f.text}</div>
                            {sub && <div className="mt-0.5 text-[13px] text-subtle">{sub}</div>}
                            {f.visibility === "private" && <div className="mt-0.5 text-[13px] text-subtle">Private: never on a resume</div>}
                            <FactExtras extras={factExtras(f)} className="mt-1.5" />
                          </td>
                          <td className={td}>{TYPE_LABEL[f.type]}</td>
                          <td className={td}>
                            <div className="text-xs text-subtle">{evidenceLabel(f, sources)}</div>
                            <q className="text-ink-2 italic">{f.evidence.quote}</q>
                          </td>
                          <td className={td}>
                            <StatusChip status={f.status} />
                            {hint && <div className="mt-1.5 text-xs text-amber-text">{hint}</div>}
                          </td>
                          <td className={td}>
                            {f.status === "verified" && <div className="mb-1.5 text-[13px] text-muted">{formatDate(f.verified_at)}</div>}
                            <FactActions
                              fact={f}
                              busy={pending.has(f.id)}
                              onAction={act}
                              onEdit={(x) => {
                                setEditError(null);
                                setEditing(x);
                              }}
                              first={f.id === firstUnverifiedId}
                            />
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              {/* Phones and tablets: one card per fact. */}
              <ul className="flex flex-col gap-3 xl:hidden" aria-label="Your facts">
                {page.map((f) => {
                  const hint = reviewHint(f, all);
                  const sub = factSubline(f, all);
                  return (
                    <li key={f.id} className="flex flex-col gap-3 rounded-xl border border-line bg-white p-4">
                      <div className="flex items-start justify-between gap-3">
                        <div className="min-w-0">
                          <div className={f.status === "rejected" ? "font-medium text-subtle line-through" : "font-medium"}>{f.text}</div>
                          {sub && <div className="mt-0.5 text-[13px] text-subtle">{sub}</div>}
                          <FactExtras extras={factExtras(f)} className="mt-1.5" />
                        </div>
                        <span className="shrink-0 text-[13px] text-muted">{TYPE_LABEL[f.type]}</span>
                      </div>
                      <div className="rounded-lg bg-ground px-3 py-2 text-sm">
                        <div className="text-xs text-subtle">{evidenceLabel(f, sources)}</div>
                        <q className="text-ink-2 italic">{f.evidence.quote}</q>
                      </div>
                      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                        <StatusChip status={f.status} />
                        {hint && <span className="text-xs text-amber-text">{hint}</span>}
                        {f.status === "verified" && <span className="text-[13px] text-muted">{formatDate(f.verified_at)}</span>}
                        {f.visibility === "private" && <span className="text-[13px] text-subtle">Private</span>}
                      </div>
                      <FactActions
                        fact={f}
                        busy={pending.has(f.id)}
                        onAction={act}
                        onEdit={(x) => {
                          setEditError(null);
                          setEditing(x);
                        }}
                        first={f.id === firstUnverifiedId}
                      />
                    </li>
                  );
                })}
              </ul>
            </>
          )}

          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-[13px] text-subtle">
              Showing {page.length} of {visible.length === counts.all ? counts.all : `${visible.length} matching (${counts.all} in all)`}{" "}
              facts. Every fact keeps its source and the exact words it came from.
            </p>
            {visible.length > shown && <Button onClick={() => setShown((s) => s + PAGE)}>Show {Math.min(PAGE, visible.length - shown)} more</Button>}
          </div>

          <section id="add-fact" aria-labelledby="add-h" className="flex scroll-mt-4 flex-col gap-4 rounded-xl border border-line bg-white p-5 sm:p-6">
            <div className="flex flex-col gap-1">
              <h2 id="add-h" tabIndex={-1} className="font-display text-xl font-semibold">
                Add a fact yourself
              </h2>
              <p className="text-sm text-muted">
                For something no import found. It starts unverified like every other fact, and you verify it in the table above.
              </p>
            </div>
            <FactForm
              key={addKey}
              initial={draftFrom()}
              submitLabel="Add fact"
              busy={addBusy}
              error={addError}
              onSubmit={addFact}
              withEvidence
            />
          </section>
        </>
      )}

      <Dialog
        open={!!editing}
        onClose={() => setEditing(null)}
        title="Edit fact"
        wide
        description={
          editing && (
            <>
              <p>
                Your edit is saved as your own words{editing.status === "verified" ? " and the fact stays verified" : ""}. Keep
                numbers, scope and verbs as they really were.
              </p>
              <p className="mt-2">
                Original evidence, kept with the fact: <q className="italic">{editing.evidence.quote}</q>
              </p>
            </>
          )
        }
      >
        {editing && (
          <FactForm
            key={editing.id}
            initial={draftFrom(editing)}
            submitLabel="Save fact"
            busy={editBusy}
            error={editError}
            onSubmit={saveEdit}
            onCancel={() => setEditing(null)}
          />
        )}
      </Dialog>
    </>
  );
}
