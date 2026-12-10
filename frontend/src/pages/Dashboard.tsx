import { useState } from "react";
import { Link } from "react-router-dom";
import { attentionChanged } from "../api/attention";
import { api } from "../api/client";
import { useLookups } from "../api/lookups";
import type { Alert, AlertStatus, DashboardSummary, Recommendation, RefreshStatus } from "../api/types";
import {
  Badge, Button, Card, Empty, ErrorBox, Loading, Modal, SeverityBadge, SimulatedBadge, Stat, StatusBadge, Table, Td,
  fmtDate, fmtDateTime, fmtNum, label, useLoad,
} from "../components/ui";
import { AttentionPanel } from "../components/AttentionPanel";
import { LastAutomaticRefresh } from "../components/RefreshAll";
import { AcceptForm, Alternatives, ModifyForm, RejectForm, SuggestedActions, alertLink, recommendationLink } from "./Alerts";

type Lookups = ReturnType<typeof useLookups>;

export default function Dashboard() {
  const { data, error, loading, reload } = useLoad(() => api.get<DashboardSummary>("/dashboard/summary"), []);
  const lookups = useLookups();
  const { resources, locations } = lookups;
  if (!data) return <div className="space-y-3"><h1 className="text-xl font-semibold">Dashboard</h1><Loading loading={loading} /><ErrorBox error={error} /></div>;

  const sev = data.open_alerts_by_severity;
  const urgent = (sev.CRITICAL ?? 0) + (sev.HIGH ?? 0);
  return (
    <div className="space-y-5">
      <h1 className="text-xl font-semibold text-slate-900">Dashboard</h1>

      <NeedsAttention data={data} lookups={lookups} reload={reload} />

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
        <Stat
          label="Active resources"
          value={fmtNum(data.active_resources)}
          hint={data.by_category.map((c) => `${fmtNum(c.active_resources)} ${label(c.category).toLowerCase()}`).join(" · ")}
        />
        <Stat
          label="Total stock"
          value={fmtNum(data.total_stock_quantity)}
          hint={data.by_category.map((c) => `${fmtNum(c.total_quantity)} ${label(c.category).toLowerCase()}`).join(" · ")}
        />
        <Stat
          label="Stock value"
          value={data.total_stock_value === null ? "—" : `${fmtNum(data.total_stock_value)} ${data.currency}`}
          hint={data.stock_lines_without_price ? `${data.stock_lines_without_price} stock lines without price` : "All stock lines priced"}
        />
        <Stat
          label="Open alerts"
          value={fmtNum(data.open_alerts)}
          tone={urgent ? "bad" : data.open_alerts ? "warn" : "default"}
          hint={urgent ? `${urgent} critical/high` : undefined}
        />
        <Stat
          label="Suggestions to review"
          value={fmtNum(data.pending_purchase_recommendations + data.pending_transfer_recommendations)}
          hint={`${data.pending_purchase_recommendations} purchase · ${data.pending_transfer_recommendations} transfer`}
        />
      </div>

      <div className="grid gap-5 xl:grid-cols-2">
        <Card title="Shortage risk" actions={<Link className="text-sm text-blue-700" to="/alerts">All alerts →</Link>}>
          {data.shortage_risks.length === 0 ? <Empty>No resources at shortage risk.</Empty> : (
            <Table head={["Resource", "Location", "Usable stock", "Why"]}>
              {data.shortage_risks.map((r) => (
                <tr key={r.alert_id}>
                  <Td className="font-medium">{r.resource_name}</Td>
                  <Td>{r.location_name ?? "All"}</Td>
                  <Td>{fmtNum(r.available_quantity)}</Td>
                  <Td className="text-slate-600">{r.reason}</Td>
                </tr>
              ))}
            </Table>
          )}
        </Card>

        <Card title="Expiring soon">
          {data.expiring_soon.length === 0 ? <Empty>No batches expire soon.</Empty> : (
            <Table head={["Resource", "Batch", "Location", "Qty", "Expiry"]}>
              {data.expiring_soon.map((e) => (
                <tr key={e.id}>
                  <Td className="font-medium">{e.resource_name}</Td>
                  <Td>{e.batch_number}</Td>
                  <Td>{e.location_name}</Td>
                  <Td>{fmtNum(e.quantity)}</Td>
                  <Td>
                    {fmtDate(e.expiry_date)}{" "}
                    {e.is_expired ? <Badge color="red">Expired</Badge> : <Badge color="amber">{e.days_to_expiry} days</Badge>}
                  </Td>
                </tr>
              ))}
            </Table>
          )}
        </Card>

        <Card title="Consumption forecasts (latest runs)" actions={<Link className="text-sm text-blue-700" to="/forecasts">Forecasts →</Link>}>
          {data.latest_forecasts.length === 0 ? <Empty>No forecasts yet.</Empty> : (
            <Table head={["Series", "Location", "Next 7 d", "Next 14 d", "Next 30 d", "Model"]}>
              {data.latest_forecasts.map((f) => {
                const p = (h: number) => f.points.find((x) => x.horizon_days === h)?.predicted_quantity;
                return (
                  <tr key={f.request_id}>
                    <Td className="font-medium">
                      {f.resource_id ? resources.find((r) => r.id === f.resource_id)?.name ?? `#${f.resource_id}` : `Category ${f.category_code}`}
                    </Td>
                    <Td>{f.location_id ? locations.find((l) => l.id === f.location_id)?.name ?? `#${f.location_id}` : "All"}</Td>
                    <Td>{fmtNum(p(7), 1)}</Td>
                    <Td>{fmtNum(p(14), 1)}</Td>
                    <Td>{fmtNum(p(30), 1)}</Td>
                    <Td className="whitespace-nowrap text-xs text-slate-500">{f.model_name} {f.model_version} <SimulatedBadge show={f.is_simulated} /></Td>
                  </tr>
                );
              })}
            </Table>
          )}
        </Card>

        <Card title="Latest stock movements" actions={<Link className="text-sm text-blue-700" to="/inventory">Inventory →</Link>}>
          <Table head={["When", "Type", "Resource", "Location", "Qty"]} empty={data.recent_movements.length === 0}>
            {data.recent_movements.map((m) => (
              <tr key={m.id}>
                <Td className="whitespace-nowrap text-slate-500">{fmtDateTime(m.created_at)}</Td>
                <Td><Badge>{label(m.movement_type)}</Badge></Td>
                <Td>{m.resource_name}</Td>
                <Td>{m.location_name}</Td>
                <Td className={m.quantity < 0 ? "text-red-700" : "text-emerald-700"}>{m.quantity > 0 ? "+" : ""}{fmtNum(m.quantity)}</Td>
              </tr>
            ))}
          </Table>
        </Card>
      </div>
      <p className="text-xs text-slate-500">
        Open purchase orders: {data.open_purchase_orders} · Open deliveries: {data.open_deliveries}.
        {data.latest_forecasts.some((f) => f.is_simulated) && " Values marked SIMULATED come from the mock ML fallback and are not real predictions."}
      </p>
    </div>
  );
}

type Decision = { kind: "accept" | "modify" | "reject"; rec: Recommendation } | null;

/** Open alerts and recommendations waiting for a decision, with the actions right here. */
function NeedsAttention({ data, lookups, reload }: { data: DashboardSummary; lookups: Lookups; reload: () => void }) {
  const [decision, setDecision] = useState<Decision>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const a = data.attention;
  const refresh = () => { reload(); attentionChanged(); };
  const done = (msg: string) => { setDecision(null); setNotice(msg); refresh(); };
  const setStatus = (alert: Alert, status: AlertStatus) => {
    setActionError(null);
    setNotice(null);
    api.patch(`/alerts/${alert.id}`, { status, version: alert.version }).then(refresh).catch((e: Error) => setActionError(e.message));
  };
  const openDecision = (kind: "accept", id: number) => {
    setActionError(null);
    api.get<Recommendation>(`/recommendations/${id}`).then((rec) => setDecision({ kind, rec })).catch((e: Error) => setActionError(e.message));
  };
  const nothing = data.recent_alerts.length === 0 && data.pending_recommendations.length === 0;
  const refresh_ = useLoad(() => api.get<RefreshStatus>("/recommendations/refresh-all/status"), []);

  return (
    <AttentionPanel
      tone={a.urgent_open_alerts > 0 ? "critical" : a.total + a.submitted_requests > 0 ? "warn" : "calm"}
      summary={a.total + a.submitted_requests === 0 ? "nothing open" : <>
        {a.open_alerts} open alert{a.open_alerts === 1 ? "" : "s"}
        {a.urgent_open_alerts > 0 && <> (<span className="font-medium text-red-700">{a.urgent_open_alerts} critical/high</span>)</>}
        {" · "}{a.pending_recommendations} recommendation{a.pending_recommendations === 1 ? "" : "s"} to decide
        {a.submitted_requests > 0 && <> · <span className="font-medium text-amber-800">{a.submitted_requests} order request{a.submitted_requests === 1 ? "" : "s"} to approve</span></>}
        {a.acknowledged_alerts > 0 && ` · ${a.acknowledged_alerts} acknowledged`}
      </>}
      links={<span className="flex gap-3 text-sm">
        {a.submitted_requests > 0 && <Link className="text-amber-800 hover:underline" to="/requests">Order requests →</Link>}
        <Link className="text-blue-700 hover:underline" to="/alerts">All alerts and recommendations →</Link>
      </span>}
    >
      <div><LastAutomaticRefresh status={refresh_.data} /></div>
      {notice && <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-800">{notice}</div>}
      <ErrorBox error={actionError} />
      {nothing ? <Empty>Nothing needs attention right now.</Empty> : (
        <div className="grid gap-4 xl:grid-cols-2">
          <Card title="Alerts">
            {data.recent_alerts.length === 0 ? <Empty>No open alerts.</Empty> : (
              <ul className="divide-y divide-slate-100">
                {data.recent_alerts.map((al) => (
                  <li key={al.id} className={`flex items-start gap-3 py-2 text-sm ${al.status === "ACKNOWLEDGED" ? "opacity-70" : ""}`}>
                    <SeverityBadge severity={al.severity} />
                    <div className="min-w-0 flex-1">
                      <Link to={alertLink(al.id)} className="font-medium text-slate-800 hover:text-blue-700">{al.title}</Link>
                      <div className="text-xs text-slate-500">
                        {label(al.alert_type)} · {al.source === "ML" ? "ML" : "Rule"}
                        {al.status === "ACKNOWLEDGED" && " · acknowledged"} <SimulatedBadge show={al.is_simulated} />
                      </div>
                      <SuggestedActions actions={al.suggested_actions} onAccept={(id) => openDecision("accept", id)} />
                    </div>
                    <div className="flex shrink-0 flex-col items-end gap-1">
                      {al.status === "OPEN" && <Button small variant="secondary" onClick={() => setStatus(al, "ACKNOWLEDGED")}>Acknowledge</Button>}
                      <Button small variant="ghost" onClick={() => setStatus(al, "RESOLVED")}>Resolve</Button>
                    </div>
                  </li>
                ))}
              </ul>
            )}
            {a.open_alerts + a.acknowledged_alerts > data.recent_alerts.length && (
              <div className="mt-2 text-xs text-slate-500">
                Showing {data.recent_alerts.length} of {a.open_alerts + a.acknowledged_alerts}. <Link className="text-blue-700" to="/alerts">See all →</Link>
              </div>
            )}
          </Card>
          <Card title="Recommendations to decide">
            {data.pending_recommendations.length === 0 ? <Empty>No recommendations waiting for a decision.</Empty> : (
              <ul className="divide-y divide-slate-100">
                {data.pending_recommendations.map((r) => (
                  <li key={r.id} className="flex items-start gap-3 py-2 text-sm">
                    <Badge color={r.recommendation_type === "PURCHASE" ? "blue" : "amber"}>{label(r.recommendation_type)}</Badge>
                    <div className="min-w-0 flex-1">
                      <Link to={recommendationLink(r.id)} className="font-medium text-slate-800 hover:text-blue-700">
                        {fmtNum(r.suggested_quantity)} {r.unit} {r.resource_name}
                      </Link>
                      <div className="text-xs text-slate-500">
                        {r.recommendation_type === "PURCHASE" && !r.supplier_name ? "supplier chosen when accepting" : `from ${r.supplier_name ?? r.source_location_name}`} → {r.destination_location_name}
                        {r.order_by && ` · order by ${fmtDate(r.order_by)}`}
                        {" "}<StatusBadge status={r.status} /> <SimulatedBadge show={r.is_simulated} />
                      </div>
                      {r.related_alerts.length > 0 && (
                        <div className="mt-0.5 text-xs text-slate-500">
                          For: {r.related_alerts.map((x) => x.title).join("; ")}
                        </div>
                      )}
                      <Alternatives rec={r} />
                    </div>
                    <div className="flex shrink-0 flex-col items-end gap-1">
                      <Button small onClick={() => setDecision({ kind: "accept", rec: r })}>Accept</Button>
                      <div className="flex gap-1">
                        <Button small variant="secondary" onClick={() => setDecision({ kind: "modify", rec: r })}>Modify</Button>
                        <Button small variant="danger" onClick={() => setDecision({ kind: "reject", rec: r })}>Reject</Button>
                      </div>
                    </div>
                  </li>
                ))}
              </ul>
            )}
            {a.pending_recommendations > data.pending_recommendations.length && (
              <div className="mt-2 text-xs text-slate-500">
                Showing {data.pending_recommendations.length} of {a.pending_recommendations}. <Link className="text-blue-700" to="/alerts?tab=recommendations">See all →</Link>
              </div>
            )}
          </Card>
        </div>
      )}
      {decision?.kind === "accept" && (
        <Modal title={`Accept recommendation #${decision.rec.id}`} onClose={() => setDecision(null)}>
          <AcceptForm rec={decision.rec} onCancel={() => setDecision(null)} onDone={done} />
        </Modal>
      )}
      {decision?.kind === "modify" && (
        <Modal title={`Modify recommendation #${decision.rec.id}`} onClose={() => setDecision(null)}>
          <ModifyForm rec={decision.rec} lookups={lookups} onCancel={() => setDecision(null)} onDone={done} />
        </Modal>
      )}
      {decision?.kind === "reject" && (
        <Modal title={`Reject recommendation #${decision.rec.id}`} onClose={() => setDecision(null)}>
          <RejectForm rec={decision.rec} onCancel={() => setDecision(null)} onDone={done} />
        </Modal>
      )}
    </AttentionPanel>
  );
}
