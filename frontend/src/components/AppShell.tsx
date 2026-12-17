"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";
import { useAuth } from "@/components/AuthProvider";
import { MetaProvider, useMeta } from "@/components/MetaProvider";
import { MOCK_MODE } from "@/lib/api/http";
import { formatDate } from "@/lib/format";
import { Loading } from "@/components/ui/Feedback";

const NAV = [
  { href: "/import", label: "Import" },
  { href: "/profile", label: "Profile" },
  { href: "/interview", label: "Interview" },
  { href: "/tailor", label: "Tailor a resume" },
  { href: "/settings", label: "API keys and privacy" },
] as const;

export function Brand({ className = "" }: { className?: string }) {
  return (
    <span className={`font-display text-[22px] font-semibold text-ink ${className}`}>
      Proof<span className="text-teal">CV</span>
    </span>
  );
}

function NavLinks({ onNavigate }: { onNavigate?: () => void }) {
  const pathname = usePathname();
  return (
    <ul className="flex flex-col gap-1">
      {NAV.map((item) => {
        const active = pathname === item.href || pathname.startsWith(`${item.href}/`);
        return (
          <li key={item.href}>
            <Link
              href={item.href}
              onClick={onNavigate}
              aria-current={active ? "page" : undefined}
              className={`flex min-h-11 items-center rounded-lg px-3 text-[15px] no-underline ${
                active ? "bg-teal-tint font-semibold text-teal-dark hover:text-teal-dark" : "text-ink-2 hover:bg-head hover:text-ink"
              }`}
            >
              {item.label}
            </Link>
          </li>
        );
      })}
    </ul>
  );
}

function NavFooter() {
  const { meta } = useMeta();
  const { logout } = useAuth();
  return (
    <div className="mt-auto flex flex-col gap-2 border-t border-line px-3 pt-4 text-[13px] leading-normal text-subtle">
      {meta && (
        <p>
          Profile version {meta.profile_version}
          <br />
          Updated {formatDate(meta.updated_at)}
        </p>
      )}
      <Link href="/privacy" className="-mx-3 flex min-h-11 items-center rounded-lg px-3 text-[15px] text-ink-2 no-underline hover:bg-head hover:text-ink">
        Privacy notice
      </Link>
      <button
        type="button"
        onClick={() => void logout()}
        className="-mx-3 flex min-h-11 items-center rounded-lg px-3 text-left text-[15px] text-ink-2 hover:bg-head hover:text-ink"
      >
        Log out
      </button>
    </div>
  );
}

function DemoBanner() {
  if (!MOCK_MODE) return null;
  return (
    <p className="w-full max-w-[1100px] rounded-lg border border-amber-line bg-amber-wash px-4 py-2 text-[13px] text-amber-ink">
      Demo mode: fictional data held in this tab only. Imports return the sample candidate&apos;s facts whatever file you choose.
    </p>
  );
}

function Shell({ children, ready }: { children: ReactNode; ready: boolean }) {
  const [menuOpen, setMenuOpen] = useState(false);
  return (
    <div className="flex min-h-screen flex-col">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:absolute focus:top-2 focus:left-2 focus:z-50 focus:rounded-lg focus:bg-white focus:px-4 focus:py-3"
      >
        Skip to content
      </a>
      <div className="flex flex-1 flex-col md:flex-row">
        {/* Phone and small tablet: top bar with a menu button. */}
        <div className="sticky top-0 z-30 border-b border-line bg-white md:hidden">
          <div className="flex items-center justify-between px-4 py-1.5">
            <Brand />
            <button
              type="button"
              aria-expanded={menuOpen}
              aria-controls="mobile-nav"
              onClick={() => setMenuOpen((o) => !o)}
              className="inline-flex min-h-11 items-center gap-2 rounded-lg border border-control px-3 text-sm font-semibold"
            >
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
                {menuOpen ? <path d="M6 6l12 12M18 6L6 18" /> : <path d="M4 7h16M4 12h16M4 17h16" />}
              </svg>
              Menu
            </button>
          </div>
          {menuOpen && (
            <nav id="mobile-nav" aria-label="Main" className="flex flex-col border-t border-line px-3 pt-2 pb-3">
              <NavLinks onNavigate={() => setMenuOpen(false)} />
              <NavFooter />
            </nav>
          )}
        </div>
        {/* Desktop: the mock's left nav. */}
        <div className="hidden w-[248px] shrink-0 border-r border-line bg-white md:block">
          <nav aria-label="Main" className="sticky top-0 flex h-screen flex-col gap-1 px-4 py-6">
            <Brand className="px-3 pb-5" />
            <NavLinks />
            <NavFooter />
          </nav>
        </div>
        <main id="main" tabIndex={-1} className="flex min-w-0 flex-1 flex-col gap-4 px-4 pt-4 pb-12 sm:px-6 lg:px-10 lg:pt-6">
          <DemoBanner />
          {!ready && <Loading label="Loading your profile…" />}
          {/* Always rendered (Next.js validates every segment for instant navigation); hidden until the session is confirmed. */}
          <div hidden={!ready} className="flex w-full max-w-[1100px] flex-col gap-6">
            {children}
          </div>
        </main>
      </div>
    </div>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const { status } = useAuth();
  const router = useRouter();
  useEffect(() => {
    if (status === "signedOut") router.replace("/login");
  }, [status, router]);
  return (
    <MetaProvider>
      <Shell ready={status === "signedIn"}>{children}</Shell>
    </MetaProvider>
  );
}
