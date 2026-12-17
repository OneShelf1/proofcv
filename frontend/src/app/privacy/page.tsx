import type { Metadata } from "next";
import Link from "next/link";
import { CONSENT_VERSION, STORAGE, TABLES, exportLabel, groupByTable, protection } from "./notice";

export const metadata: Metadata = { title: "Privacy notice" };

export default function PrivacyPage() {
  const groups = groupByTable();
  return (
    <main id="main" className="mx-auto flex w-full max-w-[1100px] flex-col gap-8 px-4 py-10 sm:px-6">
      <header className="flex flex-col gap-3">
        <p>
          <Link href="/">ProofCV</Link>
        </p>
        <h1 className="text-3xl font-semibold">Privacy notice</h1>
        <p className="text-muted">
          Notice version {CONSENT_VERSION}. This page lists every piece of data ProofCV stores about you, why, where, how it
          is protected, who can read it, how long it is kept, and how to export or delete it. It is generated from the
          same list the backend uses, so a new stored field appears here.
        </p>
      </header>

      <section className="flex flex-col gap-2">
        <h2 className="text-xl font-semibold">AI providers</h2>
        <p>
          This deployment runs with <code>AI_PROVIDER=none</code>: <strong>no data is sent to any AI provider</strong>. Imports
          are read by code, the interview asks fixed questions, and tailoring uses your verified facts in their original
          wording.
        </p>
        <p>
          If AI is ever enabled (<code>claude</code> or <code>ollama</code>), only the fields marked &quot;Sent to AI&quot; below are sent,
          after code removes contact details. Your name, phone, email, city and links are never sent to an AI provider and
          never logged; they are added only when a PDF is rendered.
        </p>
      </section>

      <section className="flex flex-col gap-2">
        <h2 className="text-xl font-semibold">Your rights (Digital Personal Data Protection Act, 2023)</h2>
        <ul className="list-disc pl-6">
          <li><strong>Access:</strong> Settings, Export: everything held, as raw JSON or JSON Resume.</li>
          <li><strong>Correction:</strong> edit or reject any fact and your contact details on the profile page.</li>
          <li><strong>Erasure:</strong> Settings, Delete everything: removes every row for your account in one step, checked by a count afterwards.</li>
          <li><strong>Withdraw consent:</strong> delete your account; nothing is processed after that. Revoke API keys at any time.</li>
          <li><strong>Grievance:</strong> raise it with the operator of this deployment (contact on the project&apos;s GitHub page). If not resolved, you may complain to the Data Protection Board of India.</li>
        </ul>
        <p>
          Where: {STORAGE}. Uploaded files and rendered PDFs are not stored; PDFs are re-rendered on request.
        </p>
      </section>

      {groups.map(([table, list]) => {
        const info = TABLES[table];
        return (
          <section key={table} className="flex flex-col gap-2" aria-labelledby={`t-${table}`}>
            <h2 id={`t-${table}`} className="text-xl font-semibold">
              {info?.title ?? table} <code className="text-sm font-normal text-muted">{table}</code>
            </h2>
            {info && (
              <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 text-[15px]">
                <dt className="font-semibold">Who can read it</dt>
                <dd>{info.readers}</dd>
                <dt className="font-semibold">Kept for</dt>
                <dd>{info.retention}</dd>
                <dt className="font-semibold">Delete</dt>
                <dd>{info.deletion}</dd>
              </dl>
            )}
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left text-[14px]">
                <thead>
                  <tr className="border-b border-line">
                    <th scope="col" className="py-1 pr-3">Field</th>
                    <th scope="col" className="py-1 pr-3">Why we keep it</th>
                    <th scope="col" className="py-1 pr-3">Protection</th>
                    <th scope="col" className="py-1 pr-3">Sent to AI</th>
                    <th scope="col" className="py-1 pr-3">Export</th>
                  </tr>
                </thead>
                <tbody>
                  {list.map((f) => (
                    <tr key={f.column} className="border-b border-line align-top">
                      <td className="py-1 pr-3"><code>{f.column}</code></td>
                      <td className="py-1 pr-3">{f.why}</td>
                      <td className="py-1 pr-3">{protection(f)}</td>
                      <td className="py-1 pr-3">{f.sent_to_ai ? "Only if AI is enabled, contact details removed" : "No"}</td>
                      <td className="py-1 pr-3">{exportLabel(f)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        );
      })}
    </main>
  );
}
