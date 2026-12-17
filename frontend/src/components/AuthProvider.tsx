"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api } from "@/lib/api/client";
import { setUnauthorizedHandler } from "@/lib/api/http";
import type { Me, Session } from "@/lib/api/types";
import { clearSession, getSession, setSession } from "@/lib/session";

type Status = "loading" | "signedOut" | "signedIn";

type AuthValue = {
  status: Status;
  me: Me | null;
  login: (email: string, password: string) => Promise<void>;
  signup: (email: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  setMe: (me: Me) => void;
  /** Drop the session locally without calling the API (after the account is deleted). */
  forget: (to?: string) => void;
};

const AuthContext = createContext<AuthValue | null>(null);

/** Full navigation, not client routing: pages kept alive by Next.js must not keep personal data after logout. */
function hardNavigate(to: string) {
  window.location.replace(to);
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<Status>("loading");
  const [me, setMeState] = useState<Me | null>(null);
  const statusRef = useRef<Status>("loading");
  useEffect(() => {
    statusRef.current = status;
  }, [status]);

  useEffect(() => {
    setUnauthorizedHandler(() => {
      const wasSignedIn = statusRef.current === "signedIn";
      clearSession();
      setMeState(null);
      setStatus("signedOut");
      // An expired or revoked session: pages kept mounted by Next.js may hold contact details and answers,
      // so leave with a full page load, as logout does. Not when already signed out (no loop on /login).
      if (wasSignedIn) hardNavigate("/login");
    });
    let cancelled = false;
    const existing = getSession();
    if (!existing) {
      queueMicrotask(() => !cancelled && setStatus("signedOut"));
    } else {
      api
        .me()
        .then((m) => {
          if (cancelled) return;
          setMeState(m);
          setStatus("signedIn");
        })
        .catch(() => {
          if (cancelled) return;
          clearSession();
          setStatus("signedOut");
        });
    }
    return () => {
      cancelled = true;
      setUnauthorizedHandler(null);
    };
  }, []);

  const accept = useCallback((s: Session) => {
    setSession({ token: s.token, expiresAt: s.expires_at });
    setMeState(s.user);
    setStatus("signedIn");
  }, []);

  const login = useCallback(
    async (email: string, password: string) => accept(await api.login({ email: email.trim(), password })),
    [accept],
  );
  const signup = useCallback(
    async (email: string, password: string) => accept(await api.signup({ email: email.trim(), password })),
    [accept],
  );
  const forget = useCallback((to = "/login") => {
    clearSession();
    setMeState(null);
    setStatus("signedOut");
    hardNavigate(to);
  }, []);
  const logout = useCallback(async () => {
    try {
      await api.logout();
    } catch {
      // The token is dropped locally either way.
    }
    forget("/login");
  }, [forget]);

  const value = useMemo<AuthValue>(
    () => ({ status, me, login, signup, logout, setMe: setMeState, forget }),
    [status, me, login, signup, logout, forget],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}
