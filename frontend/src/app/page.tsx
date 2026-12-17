import Link from "next/link";
import BackendStatus from "@/components/BackendStatus";
import { Brand } from "@/components/AppShell";
import { buttonClass } from "@/components/ui/Button";

export default function Home() {
  return (
    <main id="main" className="flex min-h-screen flex-col items-center justify-center gap-8 px-6 py-24 text-center">
      <div className="flex flex-col items-center gap-3">
        <h1>
          <Brand className="text-5xl sm:text-6xl" />
        </h1>
        <p className="max-w-md text-lg text-muted">Every line on every resume points to proof.</p>
      </div>
      <div className="flex flex-wrap justify-center gap-3">
        <Link href="/signup" className={buttonClass("primary", "md", "text-white no-underline hover:text-white")}>
          Create an account
        </Link>
        <Link href="/login" className={buttonClass("secondary", "md", "text-ink no-underline hover:text-ink")}>
          Log in
        </Link>
      </div>
      <BackendStatus />
    </main>
  );
}
