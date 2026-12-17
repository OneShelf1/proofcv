"use client";

import Link from "next/link";
import { useCallback, useEffect, useId, useMemo, useRef, useState, type FormEvent } from "react";
import { Citations, FactChip } from "@/components/FactChip";
import { useMeta } from "@/components/MetaProvider";
import { Button } from "@/components/ui/Button";
import { ErrorNote, Loading, PageHeader, StatusText } from "@/components/ui/Feedback";
import { Field, Select, TextArea, TextInput } from "@/components/ui/Field";
import { api } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { ApiError } from "@/lib/api/http";
import { AUDIENCES, type Audience, type Contact, type Fact, type HonestyReport, type Job, type Resume, type ResumeListItem } from "@/lib/api/types";
import { formatDate, formatDateTime, plural } from "@/lib/format";
import {
  findingsFor,
  groupByRole,
  honestyChecklist,
  jobLabel,
  keywordView,
  matchesJob,
  resumeLines,
  versionNumbers,
} from "@/lib/tailor";

const AUDIENCE_LABEL: Record<Audience, string> = { startup: "Startup", gcc: "GCC", mnc: "MNC", government: "Government" };
const PASTE_MIN = 50;
const PASTE_MAX = 20000;

type Failure = { message: string; report: HonestyReport };

export function TailorView() {
  const { meta, refresh: refreshMeta } = useMeta();
  const [source, setSource] = useState<"jobpulse" | "pasted">("jobpulse");
  const [jobs, setJobs] = useState<Job[] | null>(null);
  const [cursor, setCursor] = useState<string | null>(null);
  const [jobsError, setJobsError] = useState<string | null>(null);
  const [jobsBusy, setJobsBusy] = useState(false);
  const [query, setQuery] = useState("");
  const [jobId, setJobId] = useState<string | null>(null);
  const [pasted, setPasted] = useState("");
  const [audience, setAudience] = useState<Audience>("startup");
  const [maxPages, setMaxPages] = useState<1 | 2>(2);

  const [facts, setFacts] = useState<Map<string, Fact>>(new Map());
  const [factList, setFactList] = useState<Fact[]>([]);
  const [contact, setContact] = useState<Contact | null>(null);
  const [resumes, setResumes] = useState<ResumeListItem[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [resume, setResume] = useState<Resume | null>(null);
  const [opening, setOpening] = useState<string | null>(null);
  const [jobCache, setJobCache] = useState<Map<string, Job | null>>(new Map());

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [failure, setFailure] = useState<Failure | null>(null);
  const [announce, setAnnounce] = useState("");
  const resultRef = useRef<HTMLHeadingElement>(null);
  const failRef = useRef<HTMLHeadingElement>(null);

  const loadJobs = useCallback(async (after?: string) => {
    setJobsBusy(true);
    try {
      const page = await api.listJobs(after);
      setJobs((js) => (after && js ? [...js, ...page.data] : page.data));
      setCursor(page.next_cursor);
      setJobsError(null);
    } catch (err) {
      setJobsError(errorMessage(err));
    } finally {
      setJobsBusy(false);
    }
  }, []);

  const openResume = useCallback(async (id: string, focus = false) => {
    setOpening(id);
    setError(null);
    try {
      const r = await api.getResume(id);
      setResume(r);
      setFailure(null);
      if (focus) requestAnimationFrame(() => resultRef.current?.focus());
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setOpening(null);
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    Promise.all([api.listFacts(), api.listFacts({ status: "rejected" }), api.getContact(), api.listResumes()])
      .then(([active, rejected, c, list]) => {
        if (cancelled) return;
        const all = [...active.data, ...rejected.data];
        setFactList(all);
        setFacts(new Map(all.map((f) => [f.id, f])));
        setContact(c.contact);
        setResumes(list.data);
        if (list.data[0]) void openResume(list.data[0].id);
      })
      .catch((err) => !cancelled && setLoadError(errorMessage(err)));
    api
      .listJobs()
      .then((page) => {
        if (cancelled) return;
        setJobs(page.data);
        setCursor(page.next_cursor);
      })
      .catch((err) => !cancelled && setJobsError(errorMessage(err)));
    return () => {
      cancelled = true;
    };
  }, [openResume]);

  // The job behind the open resume, for its must-have keywords. Fetched once per id; null if JobPulse has none.
  const refJobId = resume?.job_ref.source === "jobpulse" ? resume.job_ref.job_id : null;
  const listedRefJob = refJobId ? (jobs?.find((j) => j.id === refJobId) ?? null) : null;
  const refJob = listedRefJob ?? (refJobId ? (jobCache.get(refJobId) ?? null) : null);
  useEffect(() => {
    if (!refJobId || listedRefJob || jobCache.has(refJobId)) return;
    let cancelled = false;
    api
      .getJob(refJobId)
      .then((j) => !cancelled && setJobCache((m) => new Map(m).set(refJobId, j)))
      .catch(() => !cancelled && setJobCache((m) => new Map(m).set(refJobId, null)));
    return () => {
      cancelled = true;
    };
  }, [refJobId, listedRefJob, jobCache]);

  const visibleJobs = useMemo(() => (jobs ?? []).filter((j) => matchesJob(j, query)), [jobs, query]);
  const selectedJob = jobs?.find((j) => j.id === jobId) ?? null;
  const versions = useMemo(() => versionNumbers(resumes ?? []), [resumes]);

  function chooseJob(j: Job) {
    setJobId(j.id);
    setAudience(j.company.type);
    setFormError(null);
  }

  async function tailor(e: FormEvent) {
    e.preventDefault();
    setFormError(null);
    setError(null);
    if (source === "jobpulse" && !jobId) {
      setFormError("Choose a job from the list, or paste a job description.");
      return;
    }
    const text = pasted.trim();
    if (source === "pasted" && (text.length < PASTE_MIN || text.length > PASTE_MAX)) {
      setFormError(`Paste the job description: ${PASTE_MIN} to ${PASTE_MAX.toLocaleString("en-IN")} characters.`);
      return;
    }
    setBusy(true);
    setAnnounce("Tailoring and checking every line…");
    try {
      const body =
        source === "jobpulse"
          ? { job_id: jobId as string, audience, max_pages: maxPages }
          : { job_description: text, audience, max_pages: maxPages };
      const made = await api.createResume(body);
      setResume(made);
      setFailure(null);
      const list = await api.listResumes().catch(() => null);
      setResumes(list ? list.data : (rs) => [made, ...(rs ?? [])]);
      setAnnounce(`Resume made. ${plural(resumeLines(made).length, "line")}, each citing verified facts.`);
      refreshMeta();
      requestAnimationFrame(() => {
        resultRef.current?.focus();
        resultRef.current?.scrollIntoView({ block: "start" });
      });
    } catch (err) {
      if (err instanceof ApiError && err.code === "honesty_check_failed" && err.body.honesty_report) {
        setFailure({ message: err.body.message, report: err.body.honesty_report });
        setResume(null);
        setAnnounce("No resume was made: the honesty checks failed.");
        requestAnimationFrame(() => failRef.current?.focus());
      } else {
        setError(errorMessage(err));
        setAnnounce("");
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageHeader
        title="Tailor a resume"
        lead={
          meta?.ai_provider === "none"
            ? "AI is off: code picks and orders your verified facts for one job, word for word. It cannot add anything."
            : "Claude picks, orders and rephrases your verified facts for one job. It cannot add anything."
        }
      />
      <p className="sr-only" role="status" aria-live="polite">
        {announce}
      </p>
      {loadError && <ErrorNote>{loadError}</ErrorNote>}

      <form onSubmit={tailor} aria-labelledby="job-h" className="flex flex-col gap-4 rounded-xl border border-line bg-white p-5 sm:p-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 id="job-h" className="font-display text-xl font-semibold">
            Job
          </h2>
          <div className="inline-flex rounded-lg border border-control p-0.5" role="group" aria-label="Job source">
            {(
              [
                ["jobpulse", "From JobPulse"],
                ["pasted", "Paste a job description"],
              ] as const
            ).map(([key, label]) => (
              <button
                key={key}
                type="button"
                aria-pressed={source === key}
                onClick={() => {
                  setSource(key);
                  setFormError(null);
                }}
                className={`min-h-11 rounded-md px-3.5 text-sm font-semibold ${source === key ? "bg-teal text-white" : "text-ink-2 hover:bg-head"}`}
              >
                {label}
              </button>
            ))}
          </div>
        </div>

        {source === "jobpulse" ? (
          <JobPicker
            jobs={jobs}
            visible={visibleJobs}
            query={query}
            onQuery={setQuery}
            selected={jobId}
            onSelect={chooseJob}
            error={jobsError}
            busy={jobsBusy}
            more={cursor ? () => void loadJobs(cursor) : null}
            onRetry={() => void loadJobs()}
          />
        ) : (
          <Field
            label="Job description"
            hint={`Paste the whole ad: ${PASTE_MIN} to ${PASTE_MAX.toLocaleString("en-IN")} characters. Only you see it; it is stored as a hash with the resume.`}
          >
            <TextArea rows={8} value={pasted} onChange={(e) => setPasted(e.target.value)} maxLength={PASTE_MAX} />
          </Field>
        )}

        {source === "jobpulse" && selectedJob && (
          <p className="rounded-lg bg-teal-wash px-3 py-2 text-sm text-ink-2">
            <span className="font-semibold text-ink">{selectedJob.title}</span> · {selectedJob.company.name} ·{" "}
            {selectedJob.location.cities.join(", ")} · {AUDIENCE_LABEL[selectedJob.company.type]} · open, posted{" "}
            {formatDate(selectedJob.posted_at)}
          </p>
        )}

        <div className="flex flex-wrap items-end gap-4">
          <Field label="Audience" className="w-44">
            <Select value={audience} onChange={(e) => setAudience(e.target.value as Audience)}>
              {AUDIENCES.map((a) => (
                <option key={a} value={a}>
                  {AUDIENCE_LABEL[a]}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Max pages" className="w-32">
            <Select value={maxPages} onChange={(e) => setMaxPages(Number(e.target.value) as 1 | 2)}>
              <option value={2}>2</option>
              <option value={1}>1</option>
            </Select>
          </Field>
          <Button type="submit" variant="primary" disabled={busy}>
            {busy ? "Tailoring and checking…" : "Tailor resume"}
          </Button>
        </div>
        <p className="text-[13px] text-subtle">
          Under 3 years of experience always gets 1 page. Audience changes order and emphasis, never the facts. Up to{" "}
          {meta?.limits.resumes_per_day ?? 20} new resumes a day.
        </p>
        <ErrorNote>{formError}</ErrorNote>
        <ErrorNote>{error}</ErrorNote>
      </form>

      {failure && <FailureState failure={failure} headingRef={failRef} />}

      {resume && !failure && (
        <ResumeResult
          resume={resume}
          version={versions.get(resume.id)}
          facts={facts}
          factList={factList}
          contact={contact}
          job={refJob}
          profileVersion={meta?.profile_version}
          headingRef={resultRef}
        />
      )}

      <Versions
        resumes={resumes}
        versions={versions}
        current={resume?.id ?? null}
        opening={opening}
        onOpen={(id) => void openResume(id, true)}
      />
    </>
  );
}

// ------------------------------------------------------------------ job picker

function JobPicker({
  jobs,
  visible,
  query,
  onQuery,
  selected,
  onSelect,
  error,
  busy,
  more,
  onRetry,
}: {
  jobs: Job[] | null;
  visible: Job[];
  query: string;
  onQuery: (q: string) => void;
  selected: string | null;
  onSelect: (j: Job) => void;
  error: string | null;
  busy: boolean;
  more: (() => void) | null;
  onRetry: () => void;
}) {
  const name = useId();
  if (error && !jobs) {
    return (
      <div className="flex flex-col gap-2">
        <ErrorNote>{`JobPulse jobs could not be loaded. ${error}`}</ErrorNote>
        <div className="flex flex-wrap gap-2">
          <Button onClick={onRetry}>Try again</Button>
        </div>
      </div>
    );
  }
  if (!jobs) return <Loading label="Loading open jobs from JobPulse…" />;
  return (
    <div className="flex flex-col gap-3">
      <Field label="Search open jobs" hint="Title, company, city or skill. Searches the jobs loaded below.">
        <TextInput type="search" value={query} onChange={(e) => onQuery(e.target.value)} placeholder="e.g. Java Bengaluru" />
      </Field>
      <fieldset className="flex flex-col gap-2">
        <legend className="sr-only">Open jobs</legend>
        {visible.length === 0 && <p className="text-sm text-muted">No loaded job matches “{query}”.</p>}
        <ul className="flex max-h-[420px] flex-col gap-2 overflow-y-auto pr-1">
          {visible.map((j) => {
            const on = j.id === selected;
            return (
              <li key={j.id}>
                <label
                  className={`flex min-h-11 cursor-pointer items-start gap-3 rounded-lg border px-3 py-2.5 ${
                    on ? "border-teal bg-teal-wash" : "border-line hover:bg-head"
                  }`}
                >
                  <input
                    type="radio"
                    name={name}
                    value={j.id}
                    checked={on}
                    onChange={() => onSelect(j)}
                    className="mt-1 size-5 shrink-0 accent-teal"
                  />
                  <span className="flex min-w-0 flex-col gap-0.5">
                    <span className="text-[15px] font-semibold text-ink">{j.title}</span>
                    <span className="text-[13px] text-muted">
                      {j.company.name} · {j.location.cities.join(", ")} ({j.location.remote}) · {AUDIENCE_LABEL[j.company.type]} ·{" "}
                      {j.experience_years.min}
                      {j.experience_years.max !== null ? `–${j.experience_years.max}` : "+"} yrs · posted {formatDate(j.posted_at)}
                    </span>
                    <span className="text-[13px] text-subtle">Must have: {j.must_have_skills.join(", ")}</span>
                  </span>
                </label>
              </li>
            );
          })}
        </ul>
      </fieldset>
      <div className="flex flex-wrap items-center gap-3">
        {more && (
          <Button onClick={more} disabled={busy}>
            {busy ? "Loading…" : "Load more jobs"}
          </Button>
        )}
        <span className="text-[13px] text-subtle">
          {plural(jobs.length, "open job")} loaded{more ? "" : ", all JobPulse has"}.
        </span>
        {error && <span className="text-[13px] text-danger">{error}</span>}
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ result

function ResumeResult({
  resume,
  version,
  facts,
  factList,
  contact,
  job,
  profileVersion,
  headingRef,
}: {
  resume: Resume;
  version: number | undefined;
  facts: Map<string, Fact>;
  factList: Fact[];
  contact: Contact | null;
  job: Job | null;
  profileVersion: number | undefined;
  headingRef: React.Ref<HTMLHeadingElement>;
}) {
  const [pdfBusy, setPdfBusy] = useState(false);
  const [pdfError, setPdfError] = useState<string | null>(null);
  const kept = resumeLines(resume);

  async function download() {
    setPdfBusy(true);
    setPdfError(null);
    try {
      const { blob, filename } = await api.resumePdf(resume.id);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10_000);
    } catch (err) {
      setPdfError(errorMessage(err));
    } finally {
      setPdfBusy(false);
    }
  }

  const reach = contact
    ? [contact.city, contact.phone, contact.email, contact.linkedin_url, contact.github_url, contact.portfolio_url]
        .filter(Boolean)
        .map((s) => (s as string).replace(/^https?:\/\//, ""))
    : [];

  return (
    <div className="flex flex-wrap items-start gap-6">
      <section aria-labelledby="resume-h" className="flex min-w-0 flex-[3_1_520px] flex-col rounded-xl border border-line bg-white">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-5 py-3">
          <div className="flex min-w-0 flex-col">
            <h2 id="resume-h" ref={headingRef} tabIndex={-1} className="text-[15px] font-semibold focus:outline-none">
              Resume {version ? `v${version}` : ""} · {plural(resume.page_count, "page")}
            </h2>
            <p className="text-[13px] text-muted">Cannot be edited: changes make a new version.</p>
          </div>
          <Button variant="primary" onClick={() => void download()} disabled={pdfBusy}>
            {pdfBusy ? "Making PDF…" : "Download PDF"}
          </Button>
        </div>
        <p className="border-b border-line px-5 py-2.5 text-[13px] text-muted">
          For {jobLabel(resume.job_ref)} · {AUDIENCE_LABEL[resume.audience]} · made {formatDateTime(resume.created_at)} from profile
          version {resume.profile_version}
          {profileVersion !== undefined && profileVersion > resume.profile_version && (
            <span className="text-amber-text"> · your profile has changed since; tailor again for a new version</span>
          )}
        </p>
        {pdfError && (
          <div className="px-5 pt-3">
            <ErrorNote>{pdfError}</ErrorNote>
          </div>
        )}
        <article aria-label="Resume preview" className="flex flex-col gap-3 px-5 py-5 sm:px-8 sm:py-7">
          <header className="flex flex-col gap-1 border-b border-line pb-3">
            <p className="font-display text-2xl font-semibold">{contact?.name ?? "Your name"}</p>
            {reach.length > 0 && <p className="text-[13px] break-words text-ink-2">{reach.join(" · ")}</p>}
            <p className="text-xs text-subtle">
              Header filled in from your encrypted contact details when the PDF is made. Never sent to AI.
            </p>
          </header>
          {resume.summary && (
            <ResumeSection name="Summary">
              <p className="text-[15px] leading-relaxed">
                {resume.summary.text}
                <Citations ids={resume.summary.fact_ids} facts={facts} />
              </p>
            </ResumeSection>
          )}
          {resume.sections.map((s) =>
            s.name === "Experience" ? (
              <ResumeSection key={s.name} name={s.name}>
                {groupByRole(s, facts, factList).map((g) => (
                  <div key={g.key} className="flex flex-col gap-1.5">
                    {g.heading && (
                      <p className="flex flex-wrap justify-between gap-x-4 text-[15px] font-semibold">
                        <span>{g.heading}</span>
                        <span className="font-normal text-muted">{g.dates}</span>
                      </p>
                    )}
                    <ul className="flex list-disc flex-col gap-1.5 pl-5 text-[15px] leading-relaxed">
                      {g.bullets.map((b, i) => (
                        <li key={i}>
                          {b.text}
                          <Citations ids={b.fact_ids} facts={facts} />
                        </li>
                      ))}
                    </ul>
                  </div>
                ))}
              </ResumeSection>
            ) : (
              <ResumeSection key={s.name} name={s.name}>
                {s.bullets.length === 1 ? (
                  <p className="text-[15px] leading-relaxed">
                    {s.bullets[0].text}
                    <Citations ids={s.bullets[0].fact_ids} facts={facts} />
                  </p>
                ) : (
                  <ul className="flex list-disc flex-col gap-1.5 pl-5 text-[15px] leading-relaxed">
                    {s.bullets.map((b, i) => (
                      <li key={i}>
                        {b.text}
                        <Citations ids={b.fact_ids} facts={facts} />
                      </li>
                    ))}
                  </ul>
                )}
              </ResumeSection>
            ),
          )}
          <p className="border-t border-line pt-3 text-xs text-subtle">
            Each chip is the verified fact a line rests on: hover over it or focus it to read the fact.
          </p>
        </article>
      </section>

      <aside className="flex min-w-0 flex-[2_1_300px] flex-col gap-4">
        <HonestyCard report={resume.honesty_report} kept={kept} facts={facts} />
        <KeywordsCard resume={resume} job={job} />
        <GapsCard resume={resume} />
      </aside>
    </div>
  );
}

function ResumeSection({ name, children }: { name: string; children: React.ReactNode }) {
  return (
    <section className="flex flex-col gap-2">
      <h3 className="border-b border-line pb-1 text-xs font-semibold tracking-wider text-teal-dark uppercase">{name}</h3>
      {children}
    </section>
  );
}

function HonestyCard({
  report,
  kept,
  facts,
  title = "Honesty report",
}: {
  report: HonestyReport;
  kept: ReturnType<typeof resumeLines>;
  facts: Map<string, Fact>;
  title?: string;
}) {
  const id = useId();
  const checks = honestyChecklist(report, kept);
  return (
    <section aria-labelledby={id} className="flex flex-col gap-3 rounded-xl border border-line bg-white p-5">
      <div className="flex items-center justify-between gap-3">
        <h2 id={id} className="text-base font-semibold">
          {title}
        </h2>
        <span
          className={`rounded-full px-2.5 py-1 text-xs font-semibold ${
            report.passed ? "bg-teal-tint text-teal-dark" : "bg-danger-wash text-danger-ink"
          }`}
        >
          {report.passed ? "Passed" : "Failed"}
        </span>
      </div>
      <ul className="flex flex-col gap-1.5 text-sm">
        {checks.map((c, i) => (
          <li key={i} className="flex gap-2">
            <span aria-hidden="true" className={c.ok ? "text-teal" : "text-amber-text"}>
              {c.ok ? "✓" : "!"}
            </span>
            <span>
              <span className="sr-only">{c.ok ? "Passed: " : "Caught: "}</span>
              {c.text}
            </span>
          </li>
        ))}
      </ul>
      {report.dropped_bullets.length > 0 && (
        <div className="flex flex-col gap-2 rounded-lg border border-amber-line bg-amber-wash p-3 text-[13px] text-amber-ink">
          <p className="font-semibold">{plural(report.dropped_bullets.length, "line")} dropped</p>
          <ul className="flex flex-col gap-3">
            {report.dropped_bullets.map((d) => (
              <li key={d.bullet_index} className="flex flex-col gap-1">
                <span className="text-ink line-through decoration-amber-text">
                  <span className="sr-only">Dropped line: </span>
                  {d.text}
                </span>
                <span>
                  {d.reason}
                  {d.fact_ids.length > 0 && (
                    <>
                      {" "}
                      Cited:
                      {d.fact_ids.map((fid) => (
                        <FactChip key={fid} id={fid} fact={facts.get(fid)} />
                      ))}
                    </>
                  )}
                </span>
                {findingsFor(report, d.bullet_index)
                  .filter((f) => !d.reason.includes(f))
                  .map((f, i) => (
                    <span key={i} className="text-amber-text">
                      {f}
                    </span>
                  ))}
              </li>
            ))}
          </ul>
        </div>
      )}
      <p className="text-xs text-subtle">Checked {formatDateTime(report.checked_at)}.</p>
    </section>
  );
}

function KeywordsCard({ resume, job }: { resume: Resume; job: Job | null }) {
  const view = keywordView(resume.keyword_coverage, job);
  const total = view.covered.length + view.missing.length;
  if (total === 0 && !view.others) return null;
  const chip = "inline-flex min-h-7 items-center rounded-full px-2.5 text-[13px]";
  return (
    <section aria-labelledby="kw-h" className="flex flex-col gap-3 rounded-xl border border-line bg-white p-5">
      <div className="flex items-center justify-between gap-3">
        <h2 id="kw-h" className="text-base font-semibold">
          {view.title}
        </h2>
        <span className="text-sm text-muted">
          {view.covered.length} of {total}
        </span>
      </div>
      <ul className="flex flex-wrap gap-1.5" aria-label="Covered on this resume">
        {view.covered.map((k) => (
          <li key={k} className={`${chip} bg-teal-tint text-teal-dark`}>
            <span aria-hidden="true">✓&nbsp;</span>
            {k}
          </li>
        ))}
      </ul>
      {view.missing.length > 0 && (
        <ul className="flex flex-wrap gap-1.5" aria-label="Not on this resume">
          {view.missing.map((k) => (
            <li key={k} className={`${chip} border border-dashed border-control-strong text-muted`}>
              {k}
            </li>
          ))}
        </ul>
      )}
      {view.others && (
        <p className="text-[13px] text-muted">
          Good to have: {view.others.covered.length} of {view.others.covered.length + view.others.missing.length} on the resume
          {view.others.covered.length > 0 ? ` (${view.others.covered.join(", ")})` : ""}.
        </p>
      )}
      <p className="text-xs text-subtle">Counted by code: a keyword counts only if a verified fact backs it and it is on the resume.</p>
    </section>
  );
}

function GapsCard({ resume }: { resume: Resume }) {
  return (
    <section aria-labelledby="gap-h" className="flex flex-col gap-3 rounded-xl border border-line bg-white p-5">
      <h2 id="gap-h" className="text-base font-semibold">
        Gaps: not on your resume
      </h2>
      {resume.gaps.length === 0 ? (
        <p className="text-sm text-ink-2">None: every requirement found in the job is backed by a verified fact.</p>
      ) : (
        <ul className="flex flex-col gap-1.5 text-sm leading-normal">
          {resume.gaps.map((g) => (
            <li key={g.skill}>
              <strong>{g.skill}</strong>: {g.reason}
            </li>
          ))}
        </ul>
      )}
      <p className="text-[13px] text-muted">If one is true, add it as a fact with evidence and verify it. Otherwise leave it off.</p>
      <Link href="/profile#add-fact" className="inline-flex min-h-11 items-center text-sm font-semibold">
        Add a true fact
      </Link>
    </section>
  );
}

function FailureState({ failure, headingRef }: { failure: Failure; headingRef: React.Ref<HTMLHeadingElement> }) {
  const empty = new Map<string, Fact>();
  return (
    <div className="flex flex-wrap items-start gap-6">
      <section
        aria-labelledby="fail-h"
        className="flex min-w-0 flex-[3_1_420px] flex-col gap-3 rounded-xl border border-danger-line bg-danger-wash p-5 text-danger-ink"
      >
        <h2 id="fail-h" ref={headingRef} tabIndex={-1} className="font-display text-xl font-semibold focus:outline-none">
          No resume was made
        </h2>
        <p className="text-[15px]">{failure.message}</p>
        <p className="text-sm">
          Nothing was stored. Every line has to cite a verified fact and pass the checks, so a resume needs verified facts
          that fit the job. <Link href="/profile">Verify more of your facts</Link> or{" "}
          <Link href="/interview">make vague bullets specific</Link>, then tailor again.
        </p>
      </section>
      <div className="flex min-w-0 flex-[2_1_300px] flex-col">
        <HonestyCard report={failure.report} kept={[]} facts={empty} title="Honesty report" />
      </div>
    </div>
  );
}

function Versions({
  resumes,
  versions,
  current,
  opening,
  onOpen,
}: {
  resumes: ResumeListItem[] | null;
  versions: Map<string, number>;
  current: string | null;
  opening: string | null;
  onOpen: (id: string) => void;
}) {
  if (!resumes) return null;
  return (
    <section aria-labelledby="versions-h" className="flex flex-col gap-3 rounded-xl border border-line bg-white p-5 sm:p-6">
      <div className="flex flex-col gap-1">
        <h2 id="versions-h" className="font-display text-xl font-semibold">
          Your resumes
        </h2>
        <p className="text-sm text-muted">Each one is kept as it was made. Changes to your profile make a new version, never edit an old one.</p>
      </div>
      {resumes.length === 0 ? (
        <p className="text-sm text-ink-2">None yet. Choose a job above to make your first.</p>
      ) : (
        <ul className="flex flex-col divide-y divide-line">
          {resumes.map((r) => {
            const on = r.id === current;
            return (
              <li key={r.id} className="flex flex-wrap items-center justify-between gap-3 py-2.5">
                <div className="flex min-w-0 flex-col">
                  <span className="text-[15px] font-semibold">
                    v{versions.get(r.id)} · {jobLabel(r.job_ref)}
                  </span>
                  <span className="text-[13px] text-muted">
                    {AUDIENCE_LABEL[r.audience]} · {plural(r.page_count, "page")} · profile version {r.profile_version} ·{" "}
                    {formatDateTime(r.created_at)}
                  </span>
                </div>
                {on ? (
                  <StatusText>Showing</StatusText>
                ) : (
                  <Button size="sm" onClick={() => onOpen(r.id)} disabled={opening !== null} aria-label={`Open resume v${versions.get(r.id)}`}>
                    {opening === r.id ? "Opening…" : "Open"}
                  </Button>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
