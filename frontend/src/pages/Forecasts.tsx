import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  Bar, BarChart, CartesianGrid, ErrorBar, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { attentionChanged } from "../api/attention";
import { api } from "../api/client";
import { useLookups } from "../api/lookups";
import type { ForecastRun, OptimizeResult, ResourceForecastView } from "../api/types";
import { PlanNotes, sourceText } from "./Alerts";
import {
  Badge, Button, Card, Empty, ErrorBox, Field, Loading, Select, SimulatedBadge, Table, Td,
  fmtDate, fmtDateTime, fmtNum, label, useLoad,
} from "../components/ui";

// Chart roles (reference palette, light mode): one series per chart, so no legend box is needed.
const SERIES_HISTORY = "#257de0";
const SERIES_FORECAST = "#f47230";
const GRID = "#e5e7eb";
const AXIS = "#64748b";
const TOOLTIP_TEXT = { color: "#0f172a" };
const CURSOR_FILL = { fill: "#f1f5f9" };

export default function ForecastsPage() {
  const lookups = useLookups();
  const [resourceId, setResourceId] = useState("");
  const [locationId, setLocationId] = useState("");
  const [historyDays, setHistoryDays] = useState("90");
  const [busy, setBusy] = useState<"forecast" | "optimize" | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [optimized, setOptimized] = useState<OptimizeResult | null>(null);
  const recs = optimized?.recommendations ?? null;
  const setRecs = (x: null) => setOptimized(x);

  // Reusable equipment is not forecast by the ML component (it needs capacity planning, not consumption forecasts).
  const planned = lookups.resources.filter((r) => r.category !== "MEDICAL_EQUIPMENT");
  const plannedOptions = planned.map((r) => ({ value: r.id, label: `${r.name} (${r.code})${r.is_active ? "" : " – inactive"}` }));
  useEffect(() => {
    if (!resourceId && planned.length) setResourceId(String(planned[0].id));
  }, [planned, resourceId]);

  const { data, error, loading, reload } = useLoad(
    () => (resourceId
      ? api.get<ResourceForecastView>(`/forecasts/${resourceId}`, { location_id: locationId, history_days: historyDays })
      : Promise.resolve(null)),
    [resourceId, locationId, historyDays],
  );

  const run = (kind: "forecast" | "optimize") => {
    setBusy(kind);
    setActionError(null);
    const call = kind === "forecast"
      ? api.post("/forecasts/generate", {
        // The forecast always uses the backend's full history (up to 365 days); "History" only sets the chart range.
        resource_id: Number(resourceId), location_id: locationId ? Number(locationId) : null,
      })
      : api.post<OptimizeResult>("/recommendations/generate", {
        resource_id: Number(resourceId), location_id: Number(locationId), regenerate_forecast: true,
      }).then((r) => setOptimized(r));
    call.then(() => { reload(); attentionChanged(); }).catch((e: Error) => setActionError(e.message)).finally(() => setBusy(null));
  };

  const resource = lookups.resources.find((r) => String(r.id) === resourceId);
  const unit = data?.unit ?? resource?.unit ?? "";
  const runData = data?.latest_run;
  const forecastBars = (runData?.points ?? []).map((p) => ({
    horizon: `Next ${p.horizon_days} days`,
    predicted: p.predicted_quantity,
    // ErrorBar takes [below, above] distances from the bar top.
    interval: p.lower_bound !== null && p.upper_bound !== null
      ? [p.predicted_quantity - p.lower_bound, p.upper_bound - p.predicted_quantity]
      : undefined,
    lower: p.lower_bound,
    upper: p.upper_bound,
  }));
  const historyTotal = (data?.history ?? []).reduce((s, h) => s + h.quantity, 0);

  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold text-slate-900">Forecasts</h1>
      <Card>
        <div className="grid items-end gap-3 md:grid-cols-5">
          <Field label="Resource"><Select value={resourceId} onChange={(v) => { setResourceId(v); setRecs(null); }} options={plannedOptions} /></Field>
          <Field label="Location"><Select value={locationId} onChange={(v) => { setLocationId(v); setRecs(null); }} options={lookups.locationOptions} placeholder="All locations" /></Field>
          <Field label="Chart history"><Select value={historyDays} onChange={setHistoryDays} options={[30, 60, 90, 180, 365].map((d) => ({ value: String(d), label: `Last ${d} days` }))} /></Field>
          <Button onClick={() => run("forecast")} disabled={!resourceId || busy !== null}>{busy === "forecast" ? "Generating…" : "Generate forecast"}</Button>
          <span title={locationId ? "" : "Choose a location: recommendations are made per location"}>
            <Button variant="secondary" onClick={() => run("optimize")} disabled={!resourceId || !locationId || busy !== null}>
              {busy === "optimize" ? "Running…" : "Get recommendations"}
            </Button>
          </span>
        </div>
        <div className="mt-3"><ErrorBox error={actionError ?? error} /></div>
      </Card>

      <Loading loading={loading && !data} />
      {data && (
        <div className="grid gap-4 xl:grid-cols-2">
          <Card title={`Daily consumption history (${unit})`}>
            {data.history.length === 0 ? <Empty>No consumption recorded for this selection yet.</Empty> : (
              <>
                <div className="h-72" role="img" aria-label={`Daily consumption, total ${historyTotal} ${unit}`}>
                  <ResponsiveContainer width="100%" height="100%">
                    <LineChart data={data.history} margin={{ top: 8, right: 8, bottom: 0, left: -8 }}>
                      <CartesianGrid stroke={GRID} vertical={false} />
                      <XAxis dataKey="date" tickFormatter={(d: string) => fmtDate(d).slice(0, 5)} tick={{ fill: AXIS, fontSize: 11 }} axisLine={false} tickLine={false} minTickGap={24} />
                      <YAxis allowDecimals={false} tick={{ fill: AXIS, fontSize: 11 }} axisLine={false} tickLine={false} />
                      <Tooltip itemStyle={TOOLTIP_TEXT} formatter={(v) => [`${fmtNum(Number(v), 1)} ${unit}`, "Consumed"]} labelFormatter={(d) => fmtDate(String(d))} />
                      <Line type="monotone" dataKey="quantity" stroke={SERIES_HISTORY} strokeWidth={2} dot={false} activeDot={{ r: 4 }} />
                    </LineChart>
                  </ResponsiveContainer>
                </div>
                <p className="mt-2 text-xs text-slate-500">
                  {fmtNum(historyTotal)} {unit} over {data.history.length} {data.history.length === 1 ? "day" : "days"} (from real consumption records; transfers are not consumption).
                </p>
              </>
            )}
          </Card>

          <Card
            title={<>Forecast total per horizon ({unit}) <SimulatedBadge show={Boolean(runData?.is_simulated)} /></>}
          >
            {!runData ? <Empty>No forecast yet. Use “Generate forecast”.</Empty> : (
              <>
                <div className="h-72" role="img" aria-label="Forecast totals per horizon with confidence interval">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={forecastBars} margin={{ top: 8, right: 8, bottom: 0, left: -8 }}>
                      <CartesianGrid stroke={GRID} vertical={false} />
                      <XAxis dataKey="horizon" tick={{ fill: AXIS, fontSize: 11 }} axisLine={false} tickLine={false} />
                      <YAxis tick={{ fill: AXIS, fontSize: 11 }} axisLine={false} tickLine={false} />
                      <Tooltip
                        itemStyle={TOOLTIP_TEXT}
                        cursor={CURSOR_FILL}
                        formatter={(v, _n, item) => {
                          const p = item.payload as { lower: number | null; upper: number | null };
                          const range = p.lower !== null && p.upper !== null ? ` (interval ${fmtNum(p.lower, 1)}–${fmtNum(p.upper, 1)})` : "";
                          return [`${fmtNum(Number(v), 1)} ${unit}${range}`, "Predicted"];
                        }}
                      />
                      <Bar dataKey="predicted" fill={SERIES_FORECAST} radius={[4, 4, 0, 0]} maxBarSize={56}>
                        <ErrorBar dataKey="interval" width={10} strokeWidth={1.5} stroke="#334155" />
                      </Bar>
                    </BarChart>
                  </ResponsiveContainer>
                </div>
                <Table head={["Horizon", "Predicted", "Lower", "Upper"]}>
                  {runData.points.map((p) => (
                    <tr key={p.horizon_days}>
                      <Td>{p.horizon_days} days</Td>
                      <Td className="font-medium">{fmtNum(p.predicted_quantity, 1)}</Td>
                      <Td>{fmtNum(p.lower_bound, 1)}</Td>
                      <Td>{fmtNum(p.upper_bound, 1)}</Td>
                    </tr>
                  ))}
                </Table>
                <p className="mt-2 text-xs text-slate-500">
                  Model {runData.model_name} {runData.model_version} · generated {fmtDateTime(runData.generated_at)} · covers from {fmtDate(runData.forecast_date)}.
                  {runData.is_simulated && " Simulated by the mock ML fallback: not a real prediction."}
                </p>
                <CalibrationNote run={runData} unit={unit} />
              </>
            )}
          </Card>
        </div>
      )}

      {recs && optimized && (
        <Card title="Recommendations from this run" actions={<Link to="/alerts?tab=recommendations" className="text-sm text-blue-700">Review and decide →</Link>}>
          {optimized.plan && <div className="mb-3 text-xs"><PlanNotes plan={optimized.plan} unit={unit} lookups={lookups} /></div>}
          {!optimized.plan && optimized.warnings.map((w) => <p key={w} className="mb-2 text-xs text-amber-700">⚠ {w}</p>)}
          {recs.length === 0 ? <Empty>The optimizer proposed no action for this resource and location{optimized.warnings.length ? " (see the warnings above)" : ""}.</Empty> : (
            <Table head={["Type", "Quantity", "From", "Order by", "Reason"]}>
              {recs.map((r) => (
                <tr key={r.id}>
                  <Td><Badge color={r.recommendation_type === "PURCHASE" ? "blue" : "amber"}>{label(r.recommendation_type)}</Badge> <SimulatedBadge show={r.is_simulated} /></Td>
                  <Td>{fmtNum(r.suggested_quantity)} {r.unit}</Td>
                  <Td>{sourceText(r)}</Td>
                  <Td>{fmtDate(r.order_by)}</Td>
                  <Td className="text-xs text-slate-600">{r.reason}</Td>
                </tr>
              ))}
            </Table>
          )}
        </Card>
      )}
    </div>
  );
}

/** v2: calibration of the forecast (planning estimates for this policy, not guarantees). */
function CalibrationNote({ run, unit }: { run: ForecastRun; unit: string }) {
  if (run.schema_version !== "2.0") return null;
  const c = run.calibration;
  return (
    <div className="mt-2 space-y-0.5 text-xs text-slate-600">
      {c ? (
        <p>
          Planning for criticality {label(c.criticality).toLowerCase()}, lead time {c.lead_time_days} days: safety stock{" "}
          <b>{fmtNum(c.safety_stock, 1)} {unit}</b>, reorder point <b>{fmtNum(c.reorder_point, 1)} {unit}</b>{" "}
          (target service level {fmtNum(c.safety_stock_details.service_level * 100, 1)}%, {c.safety_stock_details.sample_size} samples
          {c.safety_stock_details.limited_data ? ", limited data: the institutional minimum may dominate" : ""}). Estimates, not guarantees.
        </p>
      ) : <p>No complete planning policy for this resource and location: forecast only, no safety stock.</p>}
      {(run.warnings ?? []).map((w) => <p key={w} className="text-amber-700">⚠ {w}</p>)}
    </div>
  );
}
