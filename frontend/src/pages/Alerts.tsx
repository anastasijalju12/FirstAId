import { useAuth } from "../api/auth";
import { RequestOrderFromAlert } from "./Requests";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import { attentionChanged } from "../api/attention";
import { useLookups } from "../api/lookups";
import type {
  Alert, AlertBrief, AlertStatus, OperationResult, PlanSummary, PurchaseOption, Recommendation, RecommendationBrief, RecStatus,
} from "../api/types";
import {
  ActionForm, Badge, Button, Card, ErrorBox, Field, Input, Loading, Modal, Select, SeverityBadge, SimulatedBadge,
  StatusBadge, Table, Tabs, Td, fmtDate, fmtDateTime, fmtNum, label, today, useLoad,
} from "../components/ui";
import { RefreshAllPanel } from "../components/RefreshAll";
import { TransferForm } from "./Inventory";
import { WriteOffExpiredDialog, writeOffNotice, type WriteOffScope } from "../components/WriteOffExpired";

type Lookups = ReturnType<typeof useLookups>;
type Tab = "alerts" | "recommendations";

const ALERT_TYPES = [
  "PREDICTED_SHORTAGE", "LOW_STOCK", "EXPIRING_SOON", "EXCESS_STOCK", "SUPPLIER_DELAY", "DEMAND_SPIKE", "INSUFFICIENT_CAPACITY",
];
const SEVERITIES = ["CRITICAL", "HIGH", "MEDIUM", "LOW"];
const opts = (xs: string[]) => xs.map((x) => ({ value: x, label: label(x) }));

export default function AlertsPage() {
  const [params, setParams] = useSearchParams();
  const tab = (params.get("tab") as Tab) ?? "alerts";
  const focus = Number(params.get("id")) || null;
  const lookups = useLookups();
  const { isAdmin } = useAuth();
  if (!isAdmin) {
    return (
      <div className="space-y-4">
        <h1 className="text-xl font-semibold text-slate-900">Alerts</h1>
        <p className="text-sm text-slate-600">
          Alerts for your location. Acknowledge one to show you have seen it; an administrator resolves it or it is resolved
          automatically when the condition is gone (e.g. stock was replenished). Need an order? Send an order request.
        </p>
        <AlertsTab lookups={lookups} focus={focus} clearFocus={() => setParams({ tab: "alerts" })} />
      </div>
    );
  }
  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold text-slate-900">Alerts and recommendations</h1>
      <HowItWorks />
      <Tabs<Tab>
        tabs={[{ id: "alerts", label: "Alerts" }, { id: "recommendations", label: "Recommendations" }]}
        value={tab}
        onChange={(t) => setParams({ tab: t })}
      />
      {tab === "alerts"
        ? <AlertsTab lookups={lookups} focus={focus} clearFocus={() => setParams({ tab })} />
        : <RecommendationsTab lookups={lookups} focus={focus} clearFocus={() => setParams({ tab })} />}
    </div>
  );
}

/** Link to one alert or recommendation on this page. */
export const alertLink = (id: number) => `/alerts?tab=alerts&id=${id}`;
export const recommendationLink = (id: number) => `/alerts?tab=recommendations&id=${id}`;

function HowItWorks() {
  return (
    <details className="rounded-lg border border-blue-100 bg-blue-50/60 px-4 py-2 text-sm text-slate-700">
      <summary className="cursor-pointer font-medium text-blue-800">How alerts and recommendations work</summary>
      <div className="mt-2 grid gap-3 pb-1 md:grid-cols-3">
        <div>
          <div className="font-medium text-slate-900">Alerts: something needs attention</div>
          <p className="mt-1">
            <b>Rule</b> alerts (low stock, expiring soon, delayed delivery) are checked automatically after every change.
            Because some conditions arise just from time passing (a batch entering the expiry window, a delivery becoming overdue),
            “Re-check alerts now” re-evaluates them on demand.
          </p>
          <p className="mt-1"><b>ML</b> alerts (predicted shortage, demand spike, excess stock) come from forecasting and optimization runs.</p>
        </div>
        <div>
          <div className="font-medium text-slate-900">Recommendations: a proposed action</div>
          <p className="mt-1">
            A purchase or a transfer proposed by the optimizer: for one resource and location (“Get recommendations”), for all of
            them (“Refresh all recommendations”), and automatically every morning. Nothing happens until a person accepts it;
            you can also modify or reject it. A newer run replaces older <i>pending</i> proposals for the same resource and
            location; a proposal you modified is kept and shown next to the newer one (“Newer proposal”). Accepting one of
            them replaces the other.
          </p>
        </div>
        <div>
          <div className="font-medium text-slate-900">How they connect</div>
          <p className="mt-1">
            An alert and a recommendation for the same resource at the same location are linked: the alert shows
            “Suggested action”, the recommendation shows “Related alert”. Accepting a purchase creates a purchase order and an
            expected delivery; stock changes only when the delivery is received. Accepting a transfer moves stock only when you execute it.
          </p>
        </div>
      </div>
    </details>
  );
}

function FocusBanner({ what, onClear }: { what: string; onClear: () => void }) {
  return (
    <div className="mb-3 flex items-center justify-between rounded-lg border border-blue-200 bg-blue-50 px-3 py-2 text-sm text-blue-900">
      <span>Showing {what} only.</span>
      <Button small variant="ghost" onClick={onClear}>Show all</Button>
    </div>
  );
}

export function SuggestedActions({ actions, onAccept }: { actions: RecommendationBrief[]; onAccept: (id: number) => void }) {
  if (actions.length === 0) return null;
  return (
    <div className="mt-1.5 space-y-1">
      {actions.map((s) => {
        const decidable = s.status === "PENDING" || s.status === "MODIFIED";
        return (
          <div key={s.id} className="flex flex-wrap items-center gap-2 rounded-md bg-emerald-50 px-2 py-1 text-xs text-emerald-900">
            <span>
              <b>Suggested action:</b> {s.recommendation_type === "PURCHASE" ? "buy" : "transfer"} {fmtNum(s.suggested_quantity)} {s.unit}
              {s.recommendation_type === "PURCHASE"
                ? (s.supplier_name ? ` from ${s.supplier_name}` : " (supplier chosen when accepting)")
                : ` from ${s.source_location_name}`}
              {!decidable && ` (${label(s.status).toLowerCase()})`}
            </span>
            <Link className="font-medium text-blue-700 hover:underline" to={recommendationLink(s.id)}>Open #{s.id}</Link>
            {decidable && <Button small onClick={() => onAccept(s.id)}>Accept</Button>}
          </div>
        );
      })}
    </div>
  );
}

/** An edited older proposal and a newer one for the same resource and location: accepting one replaces the other. */
export function Alternatives({ rec }: { rec: Recommendation }) {
  if (!rec.alternatives?.length) return null;
  return (
    <div className="mt-1.5 space-y-0.5">
      {rec.alternatives.map((a) => (
        <div key={a.id} className="rounded-md bg-violet-50 px-2 py-1 text-xs text-violet-900">
          {a.is_newer ? "Newer proposal" : a.status === "MODIFIED" ? "Edited earlier proposal" : "Earlier proposal"}:{" "}
          <Link className="font-medium text-blue-700 hover:underline" to={recommendationLink(a.id)}>
            #{a.id} {label(a.recommendation_type).toLowerCase()} {fmtNum(a.suggested_quantity)} {rec.unit}
          </Link>
          {" "}· accepting either replaces the other
        </div>
      ))}
    </div>
  );
}

function RelatedAlerts({ alerts }: { alerts: AlertBrief[] }) {
  if (alerts.length === 0) return null;
  return (
    <div className="mt-1.5 space-y-1">
      {alerts.map((a) => (
        <div key={a.id} className="flex flex-wrap items-center gap-1.5 text-xs">
          <span className="text-slate-500">Related alert:</span>
          <SeverityBadge severity={a.severity} />
          <Link className="text-blue-700 hover:underline" to={alertLink(a.id)}>{a.title}</Link>
        </div>
      ))}
    </div>
  );
}

// ------------------------------------------------------------------ alerts

function AlertsTab({ lookups, focus, clearFocus }: { lookups: Lookups; focus: number | null; clearFocus: () => void }) {
  const [accepting, setAccepting] = useState<Recommendation | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [f, setF] = useState<Record<string, string>>({ status: "UNRESOLVED" });
  const set = (k: string) => (v: string) => setF((o) => ({ ...o, [k]: v }));
  const [actionError, setActionError] = useState<string | null>(null);
  const { isAdmin } = useAuth();
  const { data, error, loading, reload } = useLoad(
    () => api.get<Alert[]>("/alerts", {
      status: f.status === "UNRESOLVED" ? undefined : f.status,
      unresolved_only: f.status === "UNRESOLVED" ? true : undefined,
      alert_type: f.alert_type, severity: f.severity, resource_id: f.resource_id, location_id: f.location_id,
    }),
    [f],
  );
  const setStatus = (a: Alert, status: AlertStatus) => {
    setActionError(null);
    api.patch(`/alerts/${a.id}`, { status, version: a.version }).then(() => { reload(); attentionChanged(); }).catch((e: Error) => setActionError(e.message));
  };
  const evaluate = () => {
    setActionError(null);
    api.post<{ created: number; resolved: number; open_total: number }>("/alerts/evaluate")
      .then((r) => { attentionChanged(); setNotice(`Re-checked: ${r.created} new, ${r.resolved} resolved automatically, ${r.open_total} open in total.`); reload(); })
      .catch((e: Error) => setActionError(e.message));
  };
  const openAccept = (id: number) => {
    setActionError(null);
    api.get<Recommendation>(`/recommendations/${id}`).then(setAccepting).catch((e: Error) => setActionError(e.message));
  };
  const rows = data && focus ? data.filter((a) => a.id === focus) : data;
  const [writeOff, setWriteOff] = useState<WriteOffScope | null>(null);
  // Rule alert for a batch that has already expired (its title says "expired on").
  const isExpired = (a: Alert) => a.alert_type === "EXPIRING_SOON" && a.status !== "RESOLVED" && / expired on /.test(a.title)
    && a.resource_id != null && a.location_id != null;

  return (
    <Card
      title="Alerts"
      actions={isAdmin &&
        <Button variant="secondary" small onClick={evaluate}
          title="Alerts are checked automatically after every change. This re-evaluates the time-based rules now, e.g. a batch that has entered the expiry window or a delivery that became overdue since the last change.">
          Re-check alerts now
        </Button>
      }
    >
      <div className="mb-3 grid gap-3 md:grid-cols-5">
        <Field label="Status">
          <Select value={f.status} onChange={set("status")} placeholder="All"
            options={[{ value: "UNRESOLVED", label: "Unresolved (open + acknowledged)" }, ...opts(["OPEN", "ACKNOWLEDGED", "RESOLVED"])]} />
        </Field>
        <Field label="Type"><Select value={f.alert_type} onChange={set("alert_type")} placeholder="All" options={opts(ALERT_TYPES)} /></Field>
        <Field label="Severity"><Select value={f.severity} onChange={set("severity")} placeholder="All" options={opts(SEVERITIES)} /></Field>
        <Field label="Resource"><Select value={f.resource_id} onChange={set("resource_id")} placeholder="All" options={lookups.resourceOptions} /></Field>
        {isAdmin && <Field label="Location"><Select value={f.location_id} onChange={set("location_id")} placeholder="All" options={lookups.locationOptions} /></Field>}
      </div>
      {focus && <FocusBanner what={`alert #${focus}`} onClear={clearFocus} />}
      {notice && <div className="mb-3 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-800">{notice}</div>}
      <ErrorBox error={actionError ?? error} />
      <Loading loading={loading && !data} />
      {rows && (
        <Table head={["Severity", "Alert", "Resource / location", "Source", "Status", "Raised", ""]} empty={rows.length === 0}>
          {rows.map((a) => (
            <tr key={a.id}>
              <Td><SeverityBadge severity={a.severity} /></Td>
              <Td className="min-w-64">
                <div className="font-medium text-slate-800">{a.title}</div>
                <div className="text-xs text-slate-500">{label(a.alert_type)}{a.description ? ` · ${a.description}` : ""}</div>
                <SuggestedActions actions={a.suggested_actions ?? []} onAccept={openAccept} />
              </Td>
              <Td className="min-w-40">{a.resource_name ?? "—"}<div className="text-xs text-slate-500">{a.location_name ?? ""}</div></Td>
              <Td><Badge>{a.source === "ML" ? "ML" : "Rule"}</Badge> <SimulatedBadge show={a.is_simulated} /></Td>
              <Td><StatusBadge status={a.status} />{a.resolved_at && <div className="text-xs text-slate-500">{fmtDateTime(a.resolved_at)}</div>}</Td>
              <Td className="whitespace-nowrap text-xs text-slate-500">{fmtDateTime(a.created_at)}</Td>
              <Td className="whitespace-nowrap">
                <div className="flex flex-col items-start gap-1">
                  {!isAdmin && <RequestOrderFromAlert alert={a} onDone={reload} />}
                  {isExpired(a) && (
                    <Button small variant="danger" onClick={() => setWriteOff({ resource_id: a.resource_id!, location_id: a.location_id! })}>Write off expired…</Button>
                  )}
                  {a.status === "OPEN" && <Button small variant="secondary" onClick={() => setStatus(a, "ACKNOWLEDGED")}>Acknowledge</Button>}
                  {a.status === "ACKNOWLEDGED" && <Button small variant="secondary" onClick={() => setStatus(a, "OPEN")}>Unacknowledge</Button>}
                  {isAdmin && a.status !== "RESOLVED" && <Button small variant="ghost" onClick={() => setStatus(a, "RESOLVED")}>Resolve</Button>}
                </div>
              </Td>
            </tr>
          ))}
        </Table>
      )}
      {writeOff && (
        <WriteOffExpiredDialog scope={writeOff} onClose={() => setWriteOff(null)}
          onDone={(r) => { setWriteOff(null); setNotice(writeOffNotice(r)); reload(); attentionChanged(); }} />
      )}
      {accepting && (
        <Modal title={`Accept recommendation #${accepting.id}`} onClose={() => setAccepting(null)}>
          <AcceptForm rec={accepting} onCancel={() => setAccepting(null)} onDone={(m) => { setAccepting(null); setNotice(m); reload(); attentionChanged(); }} />
        </Modal>
      )}
    </Card>
  );
}

// --------------------------------------------------------- recommendations

type Dialog =
  | { kind: "accept" | "reject" | "modify" | "transfer"; rec: Recommendation }
  | null;

function RecommendationsTab({ lookups, focus, clearFocus }: { lookups: Lookups; focus: number | null; clearFocus: () => void }) {
  const [f, setF] = useState<Record<string, string>>({});
  const set = (k: string) => (v: string) => setF((o) => ({ ...o, [k]: v }));
  const [dialog, setDialog] = useState<Dialog>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const { data, error, loading, reload } = useLoad(
    () => api.get<Recommendation[]>("/recommendations", {
      status: f.status, recommendation_type: f.recommendation_type, resource_id: f.resource_id, location_id: f.location_id,
    }),
    [f],
  );
  const done = (msg: string) => { setDialog(null); setNotice(msg); reload(); attentionChanged(); };
  const rows = data && focus ? data.filter((r) => r.id === focus) : data;

  return (
    <Card title="Recommendations">
      <RefreshAllPanel onDone={() => { setNotice(null); reload(); }} />
      <div className="mb-3 grid gap-3 md:grid-cols-4">
        <Field label="Status" hint="By default superseded recommendations are hidden.">
          <Select value={f.status} onChange={set("status")} placeholder="All current"
            options={opts(["PENDING", "MODIFIED", "ACCEPTED", "COMPLETED", "REJECTED", "SUPERSEDED"] satisfies RecStatus[])} />
        </Field>
        <Field label="Type"><Select value={f.recommendation_type} onChange={set("recommendation_type")} placeholder="All" options={opts(["PURCHASE", "TRANSFER"])} /></Field>
        <Field label="Resource"><Select value={f.resource_id} onChange={set("resource_id")} placeholder="All" options={lookups.resourceOptions} /></Field>
        <Field label="Location"><Select value={f.location_id} onChange={set("location_id")} placeholder="All" options={lookups.locationOptions} /></Field>
      </div>
      {focus && <FocusBanner what={`recommendation #${focus}`} onClear={clearFocus} />}
      {notice && <div className="mb-3 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-800">{notice}</div>}
      <ErrorBox error={error} />
      <Loading loading={loading && !data} />
      {rows && (
        <Table head={["Type", "Resource", "Quantity", "From → to", "Order by", "Reason", "Status", ""]} empty={rows.length === 0}>
          {rows.map((r) => {
            const decidable = r.status === "PENDING" || r.status === "MODIFIED";
            return (
              <tr key={r.id}>
                <Td>
                  <Badge color={r.recommendation_type === "PURCHASE" ? "blue" : "amber"}>{label(r.recommendation_type)}</Badge>
                  <div className="mt-1"><SimulatedBadge show={r.is_simulated} /></div>
                </Td>
                <Td>{r.resource_name}<div className="text-xs text-slate-500">#{r.id} · {fmtDateTime(r.generated_at)}</div></Td>
                <Td className="whitespace-nowrap font-medium">
                  {fmtNum(r.suggested_quantity)} {r.unit}
                  {r.safety_stock !== null && <div className="text-xs font-normal text-slate-500">safety stock {fmtNum(r.safety_stock)}</div>}
                </Td>
                <Td>{sourceText(r)} → {r.destination_location_name}</Td>
                <Td className="whitespace-nowrap">{fmtDate(r.order_by)}</Td>
                <Td className="min-w-64 max-w-sm text-xs text-slate-600">
                  {r.reason}
                  {r.plan_warning && decidable && <div className="mt-1 rounded bg-amber-50 px-2 py-1 text-amber-800">⚠ {r.plan_warning}</div>}
                  <TransferBatches rec={r} />
                  {r.plan && <PlanNotes plan={r.plan} unit={r.unit} lookups={lookups} />}
                  {r.original_values && <ModifiedFrom rec={r} lookups={lookups} />}
                  {r.decision_note && <div className="mt-1 italic">Note: {r.decision_note}</div>}
                  <RelatedAlerts alerts={r.related_alerts ?? []} />
                  <Alternatives rec={r} />
                </Td>
                <Td>
                  <StatusBadge status={r.status} />
                  {r.purchase_order_id && <div className="mt-1 text-xs"><Link className="text-blue-700" to="/procurement?tab=orders">PO #{r.purchase_order_id}</Link></div>}
                </Td>
                <Td className="whitespace-nowrap">
                  {decidable && (
                    <div className="flex flex-col items-start gap-1">
                      <Button small onClick={() => setDialog({ kind: "accept", rec: r })}>Accept</Button>
                      <Button small variant="secondary" onClick={() => setDialog({ kind: "modify", rec: r })}>Modify</Button>
                      <Button small variant="danger" onClick={() => setDialog({ kind: "reject", rec: r })}>Reject</Button>
                    </div>
                  )}
                  {r.status === "ACCEPTED" && r.recommendation_type === "TRANSFER" && (
                    <Button small onClick={() => setDialog({ kind: "transfer", rec: r })}>Execute transfer</Button>
                  )}
                </Td>
              </tr>
            );
          })}
        </Table>
      )}

      {dialog?.kind === "accept" && (
        <Modal title={`Accept recommendation #${dialog.rec.id}`} onClose={() => setDialog(null)}>
          <AcceptForm rec={dialog.rec} onCancel={() => setDialog(null)} onDone={done} />
        </Modal>
      )}
      {dialog?.kind === "reject" && (
        <Modal title={`Reject recommendation #${dialog.rec.id}`} onClose={() => setDialog(null)}>
          <RejectForm rec={dialog.rec} onCancel={() => setDialog(null)} onDone={done} />
        </Modal>
      )}
      {dialog?.kind === "modify" && (
        <Modal title={`Modify recommendation #${dialog.rec.id}`} onClose={() => setDialog(null)}>
          <ModifyForm rec={dialog.rec} lookups={lookups} onCancel={() => setDialog(null)} onDone={done} />
        </Modal>
      )}
      {dialog?.kind === "transfer" && (
        <Modal title="Execute transfer" onClose={() => setDialog(null)}>
          <TransferForm
            lookups={lookups}
            initial={{
              recommendation_id: String(dialog.rec.id), resource_id: String(dialog.rec.resource_id),
              from_location_id: String(dialog.rec.source_location_id ?? ""), to_location_id: String(dialog.rec.destination_location_id),
              quantity: String(dialog.rec.suggested_quantity),
            }}
            onDone={(res: OperationResult) => done(`Transferred: ${res.movements.length} stock movements recorded; recommendation completed.`)}
          />
        </Modal>
      )}
    </Card>
  );
}

export function AcceptForm({ rec, onCancel, onDone }: { rec: Recommendation; onCancel: () => void; onDone: (m: string) => void }) {
  const [note, setNote] = useState("");
  const [expected, setExpected] = useState("");
  const purchase = rec.recommendation_type === "PURCHASE";
  const [supplierId, setSupplierId] = useState(rec.supplier_id ? String(rec.supplier_id) : "");
  const options = useLoad(
    () => (purchase ? api.get<PurchaseOption[]>(`/recommendations/${rec.id}/supplier-options`) : Promise.resolve([])),
    [rec.id, purchase],
  );
  const chosen = options.data?.find((o) => String(o.supplier_id) === supplierId);
  return (
    <ActionForm
      submitLabel="Accept"
      onCancel={onCancel}
      onSubmit={() => api.post<{ purchase_order: { id: number } | null; warnings: string[] }>(`/recommendations/${rec.id}/accept`, {
        version: rec.version,
        note: note || undefined, expected_date: purchase && expected ? expected : undefined,
        supplier_id: purchase && supplierId ? Number(supplierId) : undefined,
      }).then((r) => onDone((r.purchase_order
        ? `Accepted: purchase order #${r.purchase_order.id} and an expected delivery were created.`
        : "Accepted. No stock has moved yet: use “Execute transfer” to move it.") + (r.warnings.length ? ` ⚠ ${r.warnings.join(" ")}` : "")))}
    >
      <p className="text-sm text-slate-700">
        {purchase
          ? <>Creates a purchase order for <b>{fmtNum(rec.suggested_quantity)} {rec.unit}</b> of {rec.resource_name}, delivered to {rec.destination_location_name}.</>
          : <>Approves moving <b>{fmtNum(rec.suggested_quantity)} {rec.unit}</b> of {rec.resource_name} from {rec.source_location_name} to {rec.destination_location_name}. Stock moves only when you execute the transfer.</>}
      </p>
      {purchase && (
        <>
          <ErrorBox error={options.error} />
          {options.data && options.data.length === 0 && (
            <p className="text-sm text-red-700">No supplier has a current offer for this resource. Add an offer under Suppliers first.</p>
          )}
          {options.data && options.data.length > 0 && (
            <Field label="Supplier" hint="Current offers, cheapest that fit the quantity first. The recommendation does not choose a supplier.">
              <Select required value={supplierId} onChange={setSupplierId} placeholder="Choose a supplier"
                options={options.data.map((o) => ({
                  value: o.supplier_id,
                  label: `${o.supplier_name} · ${fmtNum(o.unit_price, 2)}/${rec.unit} · ${o.lead_time_days} days · total ${fmtNum(o.estimated_cost, 2)}`
                    + (o.fits_quantity ? "" : " · quantity outside offer limits"),
                }))} />
            </Field>
          )}
          {chosen && !chosen.fits_quantity && (
            <p className="text-sm text-red-700">
              This offer needs at least {fmtNum(chosen.minimum_order_quantity)}{chosen.available_quantity !== null ? ` and at most ${fmtNum(chosen.available_quantity)}` : ""} {rec.unit}: modify the quantity first.
            </p>
          )}
          {chosen?.slower_than_plan && (
            <p className="rounded bg-amber-50 px-2 py-1 text-sm text-amber-800">
              ⚠ Lead time {chosen.lead_time_days} days is longer than the planning lead time this recommendation assumed: the order may arrive too late. Review the plan.
            </p>
          )}
          <Field label="Expected delivery date (optional)" hint="Default: today + the supplier's lead time."><Input type="date" min={today()} value={expected} onChange={(e) => setExpected(e.target.value)} /></Field>
        </>
      )}
      <Field label="Note (optional)"><Input value={note} onChange={(e) => setNote(e.target.value)} /></Field>
    </ActionForm>
  );
}

export function RejectForm({ rec, onCancel, onDone }: { rec: Recommendation; onCancel: () => void; onDone: (m: string) => void }) {
  const [note, setNote] = useState("");
  return (
    <ActionForm
      submitLabel="Reject"
      onCancel={onCancel}
      onSubmit={() => api.post(`/recommendations/${rec.id}/reject`, { version: rec.version, note: note || undefined }).then(() => onDone(`Recommendation #${rec.id} rejected.`))}
    >
      <Field label="Reason (optional)"><Input value={note} onChange={(e) => setNote(e.target.value)} /></Field>
    </ActionForm>
  );
}

export function ModifyForm({ rec, lookups, onCancel, onDone }: {
  rec: Recommendation; lookups: Lookups; onCancel: () => void; onDone: (m: string) => void;
}) {
  const purchase = rec.recommendation_type === "PURCHASE";
  const [v, setV] = useState<Record<string, string>>({
    suggested_quantity: String(rec.suggested_quantity),
    supplier_id: String(rec.supplier_id ?? ""),
    source_location_id: String(rec.source_location_id ?? ""),
    destination_location_id: String(rec.destination_location_id),
    order_by: rec.order_by ?? "",
    decision_note: "",
  });
  const s = (k: string) => (e: { target: { value: string } } | string) => setV((o) => ({ ...o, [k]: typeof e === "string" ? e : e.target.value }));
  const n = (x: string) => (x === "" ? undefined : Number(x));
  return (
    <ActionForm
      submitLabel="Save changes"
      onCancel={onCancel}
      onSubmit={() => api.patch(`/recommendations/${rec.id}`, {
        version: rec.version,
        suggested_quantity: n(v.suggested_quantity),
        supplier_id: purchase ? n(v.supplier_id) : undefined,
        source_location_id: purchase ? undefined : n(v.source_location_id),
        destination_location_id: n(v.destination_location_id),
        order_by: v.order_by || undefined,
        decision_note: v.decision_note || undefined,
      }).then(() => onDone(`Recommendation #${rec.id} modified; the original values are kept. Accept it to act on it.`))}
    >
      <Field label={`Quantity (${rec.unit})`}><Input required type="number" min={1} value={v.suggested_quantity} onChange={s("suggested_quantity")} /></Field>
      {purchase
        ? <Field label="Supplier" hint="Must have a current offer for this resource. Can also be chosen when accepting.">
            <Select required={rec.supplier_id !== null} value={v.supplier_id} onChange={s("supplier_id")}
              placeholder={rec.supplier_id === null ? "Choose when accepting" : undefined} options={lookups.supplierOptions} />
          </Field>
        : <Field label="Transfer from"><Select required value={v.source_location_id} onChange={s("source_location_id")} options={lookups.locationOptions} /></Field>}
      <Field label="Destination"><Select required value={v.destination_location_id} onChange={s("destination_location_id")} options={lookups.locationOptions} /></Field>
      <Field label="Order by"><Input type="date" value={v.order_by} onChange={s("order_by")} /></Field>
      <Field label="Why the change (optional)"><Input value={v.decision_note} onChange={s("decision_note")} /></Field>
    </ActionForm>
  );
}

/** Lists only the fields the user changed, with names instead of ids. */
function ModifiedFrom({ rec, lookups }: { rec: Recommendation; lookups: Lookups }) {
  const location = (id: unknown) => lookups.locations.find((l) => l.id === id)?.name ?? "—";
  const supplier = (id: unknown) => lookups.suppliers.find((x) => x.id === id)?.name ?? "—";
  const fields: { key: keyof Recommendation; name: string; show: (v: unknown) => string }[] = [
    { key: "suggested_quantity", name: "quantity", show: (v) => `${fmtNum(Number(v))} ${rec.unit}` },
    { key: "supplier_id", name: "supplier", show: supplier },
    { key: "source_location_id", name: "from", show: location },
    { key: "destination_location_id", name: "destination", show: location },
    { key: "order_by", name: "order by", show: (v) => fmtDate(v as string | null) },
  ];
  const original = rec.original_values ?? {};
  const changes = fields
    .filter((f) => f.key in original && (original[f.key] ?? null) !== (rec[f.key] ?? null))
    .map((f) => `${f.name} ${f.show(original[f.key])}`);
  if (changes.length === 0) return null;
  return <div className="mt-1 text-violet-700">Changed from: {changes.join(", ")}</div>;
}

export function sourceText(r: Recommendation): string {
  if (r.recommendation_type === "TRANSFER") return r.source_location_name ?? "—";
  return r.supplier_name ?? "Supplier chosen when accepting";
}

/** v2 transfer: which batches the optimizer proposes to move. */
function TransferBatches({ rec }: { rec: Recommendation }) {
  const batches = rec.expected_impact?.batches as { batch_id: number; quantity: number }[] | undefined;
  if (rec.recommendation_type !== "TRANSFER" || !batches?.length) return null;
  const safe = rec.expected_impact?.donor_remains_safe;
  return (
    <div className="mt-1 text-slate-500">
      Batches: {batches.map((b) => `#${b.batch_id} × ${fmtNum(b.quantity)}`).join(", ")}
      {safe === true && " · the donor keeps its own forecast need and safety stock"}
    </div>
  );
}

/** One risk estimate in words: running out first, then dropping below the safety stock, then expiring stock. */
function riskText(r: PlanSummary["initial_risk"], unit: string): string {
  if (!r) return "—";
  const parts: string[] = [];
  if (r.shortage_quantity) parts.push(`${fmtNum(r.shortage_quantity, 1)} ${unit} short from ${fmtDate(r.stockout_date ?? null)}`);
  else if (r.stockout_date) parts.push(`stock reaches 0 on ${fmtDate(r.stockout_date)}`);
  if (r.below_safety_date) parts.push(`below safety stock from ${fmtDate(r.below_safety_date)}`);
  if (r.expired_quantity) parts.push(`${fmtNum(r.expired_quantity)} ${unit} expire unused`);
  return parts.length ? parts.join(", ") : "no shortage, stays above safety stock";
}

/** v2 plan-level results: risk without and with the plan, warnings, skipped donors. */
export function PlanNotes({ plan, unit, lookups }: { plan: PlanSummary; unit: string; lookups: Lookups }) {
  const location = (id: number) => lookups.locations.find((l) => l.id === id)?.name ?? `#${id}`;
  return (
    <div className="mt-1 space-y-0.5 text-slate-500">
      {(plan.initial_risk || plan.final_risk) && (
        <div title="Estimates over the planning horizon, assuming the forecast demand and that every action of the plan is carried out (purchases count from their arrival date).">
          Without the plan: {riskText(plan.initial_risk, unit)}. With the plan: {riskText(plan.final_risk, unit)}.
        </div>
      )}
      {plan.warnings.map((w) => <div key={w} className="text-amber-700">⚠ {w}</div>)}
      {plan.skipped_locations.length > 0 && (
        <div>Not used as donors: {plan.skipped_locations.map((s) => `${location(s.location_id)}${s.reason ? ` (${s.reason})` : ""}`).join(", ")}</div>
      )}
    </div>
  );
}
