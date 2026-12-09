import { useState, type ReactNode } from "react";
import { useAuth } from "../api/auth";

export type AttentionTone = "critical" | "warn" | "calm";

const TONE: Record<AttentionTone, { box: string; dot: string }> = {
  critical: { box: "border-red-200 bg-red-50/50", dot: "bg-red-600" },
  warn: { box: "border-amber-200 bg-amber-50/40", dot: "bg-amber-500" },
  calm: { box: "border-slate-200 bg-white", dot: "bg-emerald-500" },
};

/** "Needs attention" at the top of a dashboard: a one-line summary that expands to the full list.
 * Collapsed by default; the open/closed choice is remembered per user in this browser. */
export function AttentionPanel({ tone, summary, links, children }: {
  tone: AttentionTone; summary: ReactNode; links?: ReactNode; children: ReactNode;
}) {
  const { user } = useAuth();
  const key = `firstaid:attention-open:${user?.id ?? "anon"}`;
  const [open, setOpen] = useState(() => localStorage.getItem(key) === "1");
  const toggle = () => setOpen((o) => { localStorage.setItem(key, o ? "0" : "1"); return !o; });
  const t = TONE[tone];
  return (
    <section className={`rounded-xl border ${t.box}`}>
      <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3">
        <button onClick={toggle} aria-expanded={open} className="flex min-w-0 flex-1 items-center gap-2 text-left">
          <svg viewBox="0 0 20 20" className={`h-4 w-4 shrink-0 text-slate-500 transition-transform ${open ? "rotate-90" : ""}`} fill="currentColor" aria-hidden>
            <path d="M7 4l6 6-6 6V4z" />
          </svg>
          <span className={`h-2.5 w-2.5 shrink-0 rounded-full ${t.dot}`} aria-hidden />
          <span className="text-base font-semibold text-slate-900">Needs attention</span>
          <span className="truncate text-sm text-slate-600">{summary}</span>
          <span className="ml-1 shrink-0 text-xs text-blue-700">{open ? "Hide" : "Show"}</span>
        </button>
        {links}
      </div>
      {open && <div className="space-y-3 border-t border-black/5 px-4 pb-4 pt-3">{children}</div>}
    </section>
  );
}
