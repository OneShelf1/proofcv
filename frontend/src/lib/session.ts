/**
 * Session token storage: memory first, mirrored to sessionStorage so a reload in the same tab keeps the
 * user signed in. Never localStorage (it outlives the tab) and never a URL or a log line.
 */
const KEY = "proofcv.session";

export type StoredSession = { token: string; expiresAt: string };

let current: StoredSession | null = null;
let loaded = false;

function isLive(s: StoredSession | null): s is StoredSession {
  return !!s && Date.parse(s.expiresAt) > Date.now();
}

export function getSession(): StoredSession | null {
  if (!loaded && typeof window !== "undefined") {
    loaded = true;
    try {
      const raw = window.sessionStorage.getItem(KEY);
      const parsed: unknown = raw ? JSON.parse(raw) : null;
      if (
        parsed &&
        typeof parsed === "object" &&
        "token" in parsed &&
        "expiresAt" in parsed &&
        typeof parsed.token === "string" &&
        typeof parsed.expiresAt === "string"
      ) {
        current = { token: parsed.token, expiresAt: parsed.expiresAt };
      }
    } catch {
      current = null;
    }
  }
  if (current && !isLive(current)) clearSession();
  return current;
}

export function setSession(s: StoredSession): void {
  current = s;
  loaded = true;
  try {
    window.sessionStorage.setItem(KEY, JSON.stringify(s));
  } catch {
    // Storage can be unavailable (private mode); the in-memory copy still works for this page.
  }
}

export function clearSession(): void {
  current = null;
  loaded = true;
  try {
    window.sessionStorage.removeItem(KEY);
  } catch {
    // ignore
  }
}

export function getToken(): string | null {
  return getSession()?.token ?? null;
}
