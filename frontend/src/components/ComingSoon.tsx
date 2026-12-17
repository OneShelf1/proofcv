import Link from "next/link";
import { PageHeader } from "@/components/ui/Feedback";

export function ComingSoon({ title, lead, body }: { title: string; lead: string; body: string }) {
  return (
    <>
      <PageHeader title={title} lead={lead} />
      <section className="flex flex-col gap-3 rounded-xl border border-line bg-white p-6">
        <h2 className="text-base font-semibold">Coming next</h2>
        <p className="text-sm leading-relaxed text-ink-2">{body}</p>
        <p className="text-sm">
          Meanwhile, <Link href="/profile">review and verify your facts</Link>: only verified facts are ever used.
        </p>
      </section>
    </>
  );
}
