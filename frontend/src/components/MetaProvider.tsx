"use client";

import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { api } from "@/lib/api/client";
import type { AppMeta } from "@/lib/api/types";

type MetaValue = { meta: AppMeta | null; refresh: () => void };
const MetaContext = createContext<MetaValue>({ meta: null, refresh: () => {} });

export function MetaProvider({ children }: { children: ReactNode }) {
  const [meta, setMeta] = useState<AppMeta | null>(null);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let cancelled = false;
    api
      .meta()
      .then((m) => !cancelled && setMeta(m))
      .catch(() => {
        // The nav footer simply stays empty; pages show their own errors.
      });
    return () => {
      cancelled = true;
    };
  }, [tick]);
  const refresh = useCallback(() => setTick((t) => t + 1), []);
  return <MetaContext.Provider value={{ meta, refresh }}>{children}</MetaContext.Provider>;
}

export function useMeta(): MetaValue {
  return useContext(MetaContext);
}
