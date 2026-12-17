"use client";

import { useEffect, useState } from "react";

const API_URL = (
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000"
).replace(/\/+$/, "");

/** Give up after this long. Render's free tier can take about a minute to wake. */
const OVERALL_TIMEOUT_MS = 70_000;
/** Past this, the backend is probably cold-starting rather than just slow. */
const SLOW_AFTER_MS = 4_000;
/** Pause between retries when the host answers 502/503/504 while spinning up. */
const RETRY_DELAY_MS = 3_000;

type Status =
  | { kind: "checking" }
  | { kind: "waking" }
  | { kind: "ok"; version: string | null }
  | { kind: "unreachable" };

function sleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, ms);
    signal.addEventListener("abort", () => {
      clearTimeout(timer);
      resolve();
    });
  });
}

export default function BackendStatus() {
  const [status, setStatus] = useState<Status>({ kind: "checking" });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    let cancelled = false;

    const overallTimer = setTimeout(
      () => controller.abort(),
      OVERALL_TIMEOUT_MS,
    );
    const slowTimer = setTimeout(() => {
      if (!cancelled) setStatus({ kind: "waking" });
    }, SLOW_AFTER_MS);

    async function check() {
      while (!controller.signal.aborted) {
        try {
          const res = await fetch(`${API_URL}/health`, {
            signal: controller.signal,
            cache: "no-store",
            headers: { Accept: "application/json" },
          });
          if (res.ok) {
            const body: unknown = await res.json().catch(() => null);
            const version =
              body &&
              typeof body === "object" &&
              "version" in body &&
              typeof body.version === "string"
                ? body.version
                : null;
            return { kind: "ok", version } as const;
          }
          // A proxy in front of a sleeping service answers 502/503/504: retry.
          if (![502, 503, 504].includes(res.status)) break;
        } catch {
          // Network error (refused, DNS, CORS) or the overall timeout fired.
          break;
        }
        await sleep(RETRY_DELAY_MS, controller.signal);
      }
      return { kind: "unreachable" } as const;
    }

    check().then((result) => {
      clearTimeout(slowTimer);
      clearTimeout(overallTimer);
      if (!cancelled) setStatus(result);
    });

    return () => {
      cancelled = true;
      clearTimeout(slowTimer);
      clearTimeout(overallTimer);
      controller.abort();
    };
  }, [attempt]);

  const busy = status.kind === "checking" || status.kind === "waking";

  let message: string;
  switch (status.kind) {
    case "checking":
      message = "Checking backend…";
      break;
    case "waking":
      message = "Backend: waking up…";
      break;
    case "ok":
      message = status.version
        ? `Backend: OK (${status.version})`
        : "Backend: OK";
      break;
    case "unreachable":
      message = "Backend: unreachable";
      break;
  }

  const dotColor =
    status.kind === "ok"
      ? "bg-emerald-500"
      : status.kind === "unreachable"
        ? "bg-red-500"
        : "bg-amber-400 motion-safe:animate-pulse";

  return (
    <div className="flex flex-col items-center gap-2">
      <p
        role="status"
        aria-live="polite"
        aria-busy={busy}
        className="inline-flex items-center gap-2 rounded-full border border-zinc-200 bg-white px-4 py-1.5 text-sm text-zinc-700 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-300"
      >
        <span
          aria-hidden="true"
          className={`inline-block h-2 w-2 rounded-full ${dotColor}`}
        />
        {message}
      </p>
      {status.kind === "waking" && (
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          The free-tier server sleeps when idle; the first request can take
          about a minute.
        </p>
      )}
      {status.kind === "unreachable" && (
        <button
          type="button"
          onClick={() => {
            setStatus({ kind: "checking" });
            setAttempt((n) => n + 1);
          }}
          className="rounded-md px-3 py-1 text-xs font-medium text-zinc-700 underline underline-offset-4 hover:text-zinc-950 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-zinc-500 dark:text-zinc-300 dark:hover:text-white"
        >
          Check again
        </button>
      )}
    </div>
  );
}
