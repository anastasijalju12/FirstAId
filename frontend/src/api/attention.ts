import { useEffect, useState } from "react";
import { useLocation } from "react-router-dom";
import { api } from "./client";
import type { AttentionCounts } from "./types";

const EVENT = "firstaid:attention-changed";

/** Call after any action that can change what needs attention (alert status, recommendation decision). */
export function attentionChanged() {
  window.dispatchEvent(new Event(EVENT));
}

/** Open alerts + recommendations waiting for a decision. Refreshed on navigation, after actions and every 60 s. */
export function useAttention(): AttentionCounts | null {
  const [counts, setCounts] = useState<AttentionCounts | null>(null);
  const { pathname, search } = useLocation();
  useEffect(() => {
    let alive = true;
    const load = () => api.get<AttentionCounts>("/dashboard/attention").then((c) => alive && setCounts(c)).catch(() => {});
    load();
    const timer = window.setInterval(load, 60_000);
    window.addEventListener(EVENT, load);
    return () => { alive = false; window.clearInterval(timer); window.removeEventListener(EVENT, load); };
  }, [pathname, search]);
  return counts;
}
