"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useId, useState, type FormEvent } from "react";
import { useAuth } from "@/components/AuthProvider";
import { Brand } from "@/components/AppShell";
import { Button } from "@/components/ui/Button";
import { ErrorNote } from "@/components/ui/Feedback";
import { Field, TextInput } from "@/components/ui/Field";
import { errorMessage } from "@/lib/api/errors";
import { MOCK_MODE } from "@/lib/api/http";

export function AuthForm({ mode }: { mode: "login" | "signup" }) {
  const { status, login, signup } = useAuth();
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const hintId = useId();
  const isSignup = mode === "signup";

  useEffect(() => {
    if (status === "signedIn") router.replace(isSignup ? "/import" : "/profile");
  }, [status, router, isSignup]);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (password.length < 10) {
      setError("Use a password of at least 10 characters.");
      return;
    }
    setBusy(true);
    try {
      await (isSignup ? signup(email, password) : login(email, password));
      // Redirect happens in the effect once the session is stored.
    } catch (err) {
      setError(errorMessage(err));
      setBusy(false);
    }
  }

  return (
    <main id="main" className="flex min-h-screen items-center justify-center px-4 py-10">
      <div className="flex w-full max-w-md flex-col gap-6">
        <Link href="/" className="self-center no-underline" aria-label="ProofCV home">
          <Brand className="text-[28px]" />
        </Link>
        <section className="flex flex-col gap-5 rounded-xl border border-line bg-white p-6 sm:p-8">
          <div className="flex flex-col gap-1.5">
            <h1 className="font-display text-2xl font-semibold">{isSignup ? "Create your account" : "Log in"}</h1>
            <p className="text-sm text-muted">
              {isSignup
                ? "One verified profile, then a tailored resume for each job. Every line points to proof."
                : "Welcome back. Your facts and resumes are where you left them."}
            </p>
          </div>
          <form onSubmit={onSubmit} className="flex flex-col gap-4" noValidate>
            <Field label="Email">
              <TextInput
                type="email"
                name="email"
                autoComplete="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
              />
            </Field>
            <Field label="Password" hint={<span id={hintId}>At least 10 characters.</span>}>
              <TextInput
                type="password"
                name="password"
                autoComplete={isSignup ? "new-password" : "current-password"}
                required
                minLength={10}
                maxLength={128}
                aria-describedby={hintId}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
            </Field>
            <ErrorNote>{error}</ErrorNote>
            <Button type="submit" variant="primary" disabled={busy || !email || !password}>
              {busy ? (isSignup ? "Creating account…" : "Logging in…") : isSignup ? "Create account" : "Log in"}
            </Button>
          </form>
          {isSignup && (
            <p className="text-[13px] leading-relaxed text-muted">
              Your email is stored only as a keyed hash for login. Before your first upload we show you exactly what is kept and
              ask for your consent.
            </p>
          )}
        </section>
        <p className="text-center text-sm text-muted">
          {isSignup ? "Already have an account? " : "New to ProofCV? "}
          <Link href={isSignup ? "/login" : "/signup"} className="font-semibold">
            {isSignup ? "Log in" : "Create an account"}
          </Link>
        </p>
        {MOCK_MODE && (
          <p className="rounded-lg border border-amber-line bg-amber-wash px-4 py-3 text-[13px] leading-relaxed text-amber-ink">
            Demo mode: any email and a 10+ character password work. Log in to see the sample candidate; sign up to start
            empty and try the consent notice and imports. Data stays in this tab.
          </p>
        )}
      </div>
    </main>
  );
}
