import type { ReactNode } from "react";

export function ErrorNote({ children }: { children: ReactNode }) {
  if (!children) return null;
  return (
    <p role="alert" className="rounded-lg border border-danger-line bg-danger-wash px-3 py-2 text-sm text-danger-ink">
      {children}
    </p>
  );
}

export function StatusText({ children }: { children: ReactNode }) {
  return (
    <p role="status" aria-live="polite" className="text-sm text-teal-dark">
      {children}
    </p>
  );
}

export function Loading({ label = "Loading…" }: { label?: string }) {
  return (
    <p role="status" aria-live="polite" className="py-8 text-center text-sm text-muted">
      {label}
    </p>
  );
}

export function PageHeader({ title, lead, aside }: { title: string; lead?: ReactNode; aside?: ReactNode }) {
  return (
    <header className="flex flex-wrap items-end justify-between gap-4">
      <div className="flex min-w-0 flex-col gap-1.5">
        <h1 className="font-display text-[28px] leading-tight font-semibold sm:text-[32px]">{title}</h1>
        {lead && <p className="text-[15px] text-muted">{lead}</p>}
      </div>
      {aside}
    </header>
  );
}
