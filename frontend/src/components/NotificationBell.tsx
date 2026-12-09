import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../api/client";
import type { AppNotification } from "../api/types";
import { fmtDateTime } from "./ui";

const POLL_MS = 30_000;

/** Bell with the unread count; the panel lists the latest notifications. Polls every 30 s. */
export function NotificationBell() {
  const [unread, setUnread] = useState(0);
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<AppNotification[] | null>(null);
  const navigate = useNavigate();
  const ref = useRef<HTMLDivElement>(null);

  const loadCount = useCallback(() => {
    api.get<{ unread: number }>("/notifications/unread-count").then((r) => setUnread(r.unread)).catch(() => {});
  }, []);
  const loadItems = useCallback(() => {
    api.get<AppNotification[]>("/notifications", { limit: 30 }).then(setItems).catch(() => setItems([]));
  }, []);

  useEffect(() => {
    loadCount();
    const t = window.setInterval(() => { loadCount(); if (open) loadItems(); }, POLL_MS);
    return () => window.clearInterval(t);
  }, [loadCount, loadItems, open]);
  useEffect(() => {
    if (!open) return;
    loadItems();
    const close = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open, loadItems]);

  const openItem = (n: AppNotification) => {
    const go = () => { setOpen(false); if (n.link) navigate(n.link); };
    if (n.read_at) return go();
    api.post(`/notifications/${n.id}/read`).then(() => { loadCount(); go(); }).catch(go);
  };
  const readAll = () => api.post("/notifications/read-all").then(() => { setUnread(0); loadItems(); }).catch(() => {});

  return (
    <div className="relative" ref={ref}>
      <button
        onClick={() => setOpen((o) => !o)}
        aria-label={`Notifications${unread ? ` (${unread} unread)` : ""}`}
        className="relative rounded-lg p-1.5 text-slate-600 hover:bg-slate-100 hover:text-slate-900"
      >
        <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth={1.8} aria-hidden>
          <path d="M6 8a6 6 0 1 1 12 0c0 7 3 9 3 9H3s3-2 3-9" /><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0" />
        </svg>
        {unread > 0 && (
          <span className="absolute -right-1 -top-1 min-w-4 rounded-full bg-red-600 px-1 text-center text-[10px] font-semibold leading-4 text-white">
            {unread > 99 ? "99+" : unread}
          </span>
        )}
      </button>
      {open && (
        <div className="fixed left-4 top-14 z-50 w-96 max-w-[calc(100vw-2rem)] rounded-xl border border-slate-200 bg-white shadow-lg">
          <div className="flex items-center justify-between border-b border-slate-100 px-4 py-2">
            <span className="text-sm font-semibold text-slate-900">Notifications</span>
            {unread > 0 && <button onClick={() => void readAll()} className="text-xs font-medium text-blue-700 hover:underline">Mark all as read</button>}
          </div>
          <div className="max-h-96 overflow-y-auto">
            {items === null && <div className="px-4 py-3 text-sm text-slate-500">Loading…</div>}
            {items?.length === 0 && <div className="px-4 py-3 text-sm text-slate-500">No notifications yet.</div>}
            {items?.map((n) => (
              <button key={n.id} onClick={() => openItem(n)}
                className={`block w-full border-b border-slate-50 px-4 py-2 text-left hover:bg-slate-50 ${n.read_at ? "" : "bg-blue-50/50"}`}>
                <div className="flex items-start gap-2">
                  {!n.read_at && <span className="mt-1.5 h-2 w-2 shrink-0 rounded-full bg-blue-600" aria-label="unread" />}
                  <div className="min-w-0">
                    <div className={`text-sm ${n.read_at ? "text-slate-700" : "font-medium text-slate-900"}`}>{n.title}</div>
                    {n.body && <div className="truncate text-xs text-slate-500">{n.body}</div>}
                    <div className="text-[11px] text-slate-400">{fmtDateTime(n.created_at)}</div>
                  </div>
                </div>
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
