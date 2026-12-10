import { useState } from "react";
import { attentionChanged } from "../api/attention";
import { api } from "../api/client";
import type { JobRun, RefreshStatus } from "../api/types";
import { Badge, Button, ErrorBox, fmtDate, fmtDateTime, useLoad } from "./ui";

const STATUS_COLOR = { SUCCEEDED: "green", PARTIAL: "amber", FAILED: "red", RUNNING: "blue" } as const;
const STATUS_TEXT = { SUCCEEDED: "completed", PARTIAL: "completed with errors", FAILED: "failed", RUNNING: "running" } as const;

function runText(run: JobRun) {
  const s = run.summary;
  if (!s || run.status === "RUNNING") return "";
  if (s.error) return s.error;
  return `${s.processed} of ${s.pairs_total} resource/location pairs, ${s.recommendations_created} recommendation(s)` +
    (s.failed ? `, ${s.failed} failed` : "");
}

/** One line: when the daily refresh last ran and when it runs next. */
export function LastAutomaticRefresh({ status }: { status: RefreshStatus | null }) {
  if (!status) return null;
  const last = status.last_scheduled_run;
  return (
    <span className="text-xs text-slate-500">
      Last automatic refresh:{" "}
      {last ? <>{fmtDateTime(last.finished_at ?? last.started_at)} <Badge color={STATUS_COLOR[last.status]} title={runText(last)}>{STATUS_TEXT[last.status]}</Badge></> : "none yet"}
      {status.daily_enabled
        ? <> · runs daily at {status.daily_time}{status.next_scheduled_at && <> (next {fmtDateTime(status.next_scheduled_at)})</>}</>
        : " · daily run is switched off"}
    </span>
  );
}

/** "Refresh all recommendations" button, the result of the last click and the daily-run status line. */
export function RefreshAllPanel({ onDone }: { onDone?: () => void }) {
  const status = useLoad(() => api.get<RefreshStatus>("/recommendations/refresh-all/status"), []);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<JobRun | null>(null);
  const [error, setError] = useState<string | null>(null);
  const running = busy || !!status.data?.running;
  const run = () => {
    setBusy(true);
    setError(null);
    setResult(null);
    api.post<JobRun>("/recommendations/refresh-all")
      .then((r) => { setResult(r); onDone?.(); attentionChanged(); })
      .catch((e: Error) => setError(e.message))
      .finally(() => { setBusy(false); status.reload(); });
  };
  const s = result?.summary;
  return (
    <div className="mb-3 space-y-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="text-sm text-slate-700">
          <div>Forecast and optimize every active resource at every location with stock, in one go.</div>
          <LastAutomaticRefresh status={status.data} />
        </div>
        <Button onClick={run} disabled={running}>{running ? "Refreshing…" : "Refresh all recommendations"}</Button>
      </div>
      <ErrorBox error={error} />
      {result && s && (
        <div className={`rounded-md px-3 py-2 text-sm ${result.status === "SUCCEEDED" ? "bg-emerald-50 text-emerald-900" : "bg-amber-50 text-amber-900"}`}>
          {s.error ? <>Refresh failed: {s.error}</> : <>
            Refreshed {s.processed} of {s.pairs_total} resource/location pairs{s.as_of_date ? ` with data up to ${fmtDate(s.as_of_date)}` : ""} in {s.duration_seconds} s:{" "}
            <b>{s.recommendations_created} recommendation(s)</b>{s.alerts_raised ? `, ${s.alerts_raised} ML alert(s)` : ""}.
            Older undecided recommendations for the same resource and location were replaced.
            {s.is_simulated && " Results are SIMULATED (mock ML fallback)."}
            {s.failed > 0 && (
              <ul className="mt-1 list-disc pl-5 text-xs">
                {s.failures.map((f) => <li key={`${f.resource_id}-${f.location_id}`}>{f.resource_name} at {f.location_name}{f.stage ? ` (${f.stage})` : ""}: {f.error}</li>)}
                {s.failed > s.failures.length && <li>… and {s.failed - s.failures.length} more</li>}
              </ul>
            )}
          </>}
        </div>
      )}
    </div>
  );
}
