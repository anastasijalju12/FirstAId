import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { attentionChanged } from "../api/attention";
import { useAuth } from "../api/auth";
import { api } from "../api/client";
import { useLookups } from "../api/lookups";
import type { Alert, Offer, OrderRequest } from "../api/types";
import { alertLink } from "./Alerts";
import {
  ActionForm, Badge, Button, Card, ErrorBox, Field, Input, Loading, Modal, Select, Table, Td, fmtDate, fmtDateTime, fmtNum,
  today, useLoad,
} from "../components/ui";

type Lookups = ReturnType<typeof useLookups>;
type Dialog = { kind: "new" } | { kind: "approve" | "reject"; r: OrderRequest } | null;

const STATUS_COLOR = { SUBMITTED: "amber", APPROVED: "green", REJECTED: "red", CANCELLED: "gray" } as const;

/** Local user: send order requests for their location and follow them. Admin: the approval board. */
export default function RequestsPage() {
  const { user, isAdmin } = useAuth();
  const lookups = useLookups();
  const [params, setParams] = useSearchParams();
  const focus = Number(params.get("id")) || null;
  const [status, setStatus] = useState(isAdmin && !focus ? "SUBMITTED" : "");
  // Opened from a notification (?id=...): show that request whatever its status (it may be cancelled or decided by now).
  useEffect(() => { if (focus) setStatus(""); }, [focus]);
  const { data, error, loading, reload } = useLoad(() => api.get<OrderRequest[]>("/order-requests", { status }), [status]);
  const [dialog, setDialog] = useState<Dialog>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const done = (msg: string) => { setDialog(null); setNotice(msg); reload(); attentionChanged(); };
  const cancel = (r: OrderRequest) => {
    setActionError(null);
    api.post(`/order-requests/${r.id}/cancel`, { version: r.version })
      .then(() => done(`Request #${r.id} cancelled.`)).catch((e: Error) => { setActionError(e.message); reload(); });
  };
  const rows = data && focus ? data.filter((r) => r.id === focus) : data;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-xl font-semibold text-slate-900">Order requests</h1>
        {!isAdmin && <Button onClick={() => setDialog({ kind: "new" })}>New order request</Button>}
      </div>
      <p className="text-sm text-slate-600">
        {isAdmin
          ? "Requests sent by locations. Approving one means you have placed the order with the supplier: it creates a purchase order and an expected delivery to that location, and the requester is notified."
          : `Ask an administrator to order something for ${user?.location_name}. You are notified when it is approved (the delivery then appears under Deliveries) or rejected.`}
      </p>
      <Card>
        <div className="mb-3 flex flex-wrap items-end gap-3">
          <Field label="Status">
            <Select value={status} onChange={setStatus} placeholder="All"
              options={[{ value: "SUBMITTED", label: "Waiting for approval" }, { value: "APPROVED", label: "Approved" },
                { value: "REJECTED", label: "Rejected" }, { value: "CANCELLED", label: "Cancelled" }]} />
          </Field>
        </div>
        {focus && (
          <div className="mb-3 flex items-center justify-between gap-2 rounded-lg border border-blue-200 bg-blue-50 px-3 py-2 text-sm text-blue-900">
            <span>Showing request #{focus} only{rows && rows.length === 0 ? " (not found)" : ""}.</span>
            <Button small variant="secondary" onClick={() => { setParams({}); setStatus(isAdmin ? "SUBMITTED" : ""); }}>Show all requests</Button>
          </div>
        )}
        {notice && <div className="mb-3 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-800">{notice}</div>}
        <ErrorBox error={actionError ?? error} />
        <Loading loading={loading && !data} />
        {rows && (
          <Table head={["", "#", "Resource", "Quantity", "Location", "Needed by", "Requested", "Status"]} empty={rows.length === 0}>
            {rows.map((r) => (
              <tr key={r.id}>
                <Td className="whitespace-nowrap">
                  {r.status === "SUBMITTED" && isAdmin && (
                    <div className="flex flex-col items-start gap-1">
                      <Button small onClick={() => setDialog({ kind: "approve", r })}>Approve…</Button>
                      <Button small variant="ghost" onClick={() => setDialog({ kind: "reject", r })}>Reject…</Button>
                    </div>
                  )}
                  {r.status === "SUBMITTED" && !isAdmin && r.requested_by_user_id === user?.id && (
                    <Button small variant="ghost" onClick={() => cancel(r)}>Cancel request</Button>
                  )}
                </Td>
                <Td className="text-xs text-slate-500">{r.id}</Td>
                <Td className="min-w-48">
                  <div className="font-medium">{r.resource_name}</div>
                  {r.note && <div className="text-xs text-slate-500">“{r.note}”</div>}
                </Td>
                <Td className="whitespace-nowrap">{fmtNum(r.quantity)} {r.unit}</Td>
                <Td>{r.location_name}</Td>
                <Td className="whitespace-nowrap">{fmtDate(r.needed_by)}</Td>
                <Td className="whitespace-nowrap text-xs text-slate-500">{fmtDateTime(r.created_at)}<div>{r.requested_by_name ?? ""}</div></Td>
                <Td className="min-w-40">
                  <Badge color={STATUS_COLOR[r.status]}>{r.status === "SUBMITTED" ? "Waiting" : r.status.charAt(0) + r.status.slice(1).toLowerCase()}</Badge>
                  {r.reviewed_by_name && <div className="text-xs text-slate-500">by {r.reviewed_by_name}, {fmtDateTime(r.reviewed_at)}</div>}
                  {r.status === "CANCELLED" && <div className="text-xs text-slate-500">by the requester, {fmtDateTime(r.updated_at)}</div>}
                  {r.purchase_order_id && <div className="text-xs text-slate-500">Purchase order #{r.purchase_order_id}</div>}
                  {r.alert_id && <Link to={alertLink(r.alert_id)} className="block text-xs text-blue-700 hover:underline">From alert #{r.alert_id}</Link>}
                  {r.review_note && <div className="text-xs text-slate-600">“{r.review_note}”</div>}
                </Td>
              </tr>
            ))}
          </Table>
        )}
      </Card>
      {dialog?.kind === "new" && (
        <Modal title="New order request" onClose={() => setDialog(null)}>
          <RequestForm lookups={lookups} onCancel={() => setDialog(null)} onDone={(r) => done(`Request #${r.id} sent to the administrators.`)} />
        </Modal>
      )}
      {dialog?.kind === "approve" && (
        <Modal title={`Approve request #${dialog.r.id}`} onClose={() => setDialog(null)}>
          <ApproveForm r={dialog.r} onCancel={() => setDialog(null)}
            onDone={(x) => done(`Request #${x.id} approved: purchase order #${x.purchase_order_id} created, delivery expected at ${x.location_name}.`)} />
        </Modal>
      )}
      {dialog?.kind === "reject" && (
        <Modal title={`Reject request #${dialog.r.id}`} onClose={() => setDialog(null)}>
          <RejectRequestForm r={dialog.r} onCancel={() => setDialog(null)} onDone={(x) => done(`Request #${x.id} rejected; the requester was notified.`)} />
        </Modal>
      )}
    </div>
  );
}

interface RequestTemplate {
  alert_id: number;
  alert_title: string;
  resource_id: number;
  resource_name: string;
  unit: string;
  location_name: string;
  quantity: number | null;
  quantity_basis: "recommendation" | "safety_stock" | null;
  needed_by: string | null;
  note: string;
  existing_request_id: number | null;
}

const ORDERABLE_ALERTS = new Set(["LOW_STOCK", "PREDICTED_SHORTAGE", "EXPIRING_SOON", "DEMAND_SPIKE", "SUPPLIER_DELAY", "INSUFFICIENT_CAPACITY"]);

/** Local users: "Request order" on an alert opens an order request prefilled from it. If a request for that
 * resource is already waiting, a link to it is shown instead. */
export function RequestOrderFromAlert({ alert, onDone }: { alert: Alert; onDone?: (r: OrderRequest) => void }) {
  const [template, setTemplate] = useState<RequestTemplate | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sent, setSent] = useState<OrderRequest | null>(null);
  const waiting = sent?.id ?? alert.open_request_id ?? template?.existing_request_id ?? null;
  if (!alert.resource_id || !alert.location_id || alert.status === "RESOLVED" || !ORDERABLE_ALERTS.has(alert.alert_type)) return null;
  if (waiting) {
    return <Link to={`/requests?id=${waiting}`} className="text-xs font-medium text-amber-800 hover:underline">Request #{waiting} waiting for approval →</Link>;
  }
  const open = () => {
    setError(null);
    api.get<RequestTemplate>("/order-requests/template", { alert_id: alert.id }).then(setTemplate).catch((e: Error) => setError(e.message));
  };
  return (
    <>
      <Button small variant="secondary" onClick={open}>Request order…</Button>
      {error && <div className="text-xs text-red-700">{error}</div>}
      {template && !template.existing_request_id && (
        <Modal title="Order request from an alert" onClose={() => setTemplate(null)}>
          <RequestForm template={template} onCancel={() => setTemplate(null)}
            onDone={(r) => { setTemplate(null); setSent(r); attentionChanged(); onDone?.(r); }} />
        </Modal>
      )}
    </>
  );
}

function RequestForm({ lookups, template, onCancel, onDone }: {
  lookups?: Lookups; template?: RequestTemplate; onCancel: () => void; onDone: (r: OrderRequest) => void;
}) {
  const [v, setV] = useState<Record<string, string>>(template ? {
    resource_id: String(template.resource_id), quantity: template.quantity ? String(template.quantity) : "",
    needed_by: template.needed_by ?? "", note: template.note,
  } : {});
  const s = (k: string) => (e: { target: { value: string } } | string) => setV((o) => ({ ...o, [k]: typeof e === "string" ? e : e.target.value }));
  return (
    <ActionForm submitLabel="Send request" onCancel={onCancel}
      onSubmit={() => api.post<OrderRequest>("/order-requests", {
        resource_id: Number(v.resource_id), quantity: Number(v.quantity), needed_by: v.needed_by || undefined, note: v.note || undefined,
        alert_id: template?.alert_id,
      }).then(onDone)}>
      {template ? (
        <div className="rounded-lg bg-slate-50 px-3 py-2 text-sm text-slate-700">
          <div><b>{template.resource_name}</b> for {template.location_name}</div>
          <div className="text-xs text-slate-500">Alert #{template.alert_id}: {template.alert_title}</div>
        </div>
      ) : (
        <Field label="Resource"><Select required value={v.resource_id} onChange={s("resource_id")} placeholder="Choose…"
          options={(lookups?.resources ?? []).filter((r) => r.is_active).map((r) => ({ value: r.id, label: `${r.name} (${r.unit})` }))} /></Field>
      )}
      <div className="grid grid-cols-2 gap-3">
        <Field label={template ? `Quantity (${template.unit})` : "Quantity"} hint={
          template?.quantity_basis === "recommendation" ? "Suggested by the latest planning run for your location."
            : template?.quantity_basis === "safety_stock" ? "Enough to get back to the safety stock."
              : template ? "No suggestion available: enter the quantity you need." : undefined}>
          <Input required type="number" min={1} value={v.quantity ?? ""} onChange={s("quantity")} />
        </Field>
        <Field label="Needed by (optional)"><Input type="date" min={today()} value={v.needed_by ?? ""} onChange={s("needed_by")} /></Field>
      </div>
      <Field label="Note (optional)"><Input value={v.note ?? ""} onChange={s("note")} placeholder="Why, or anything the administrator should know" /></Field>
    </ActionForm>
  );
}

function ApproveForm({ r, onCancel, onDone }: { r: OrderRequest; onCancel: () => void; onDone: (r: OrderRequest) => void }) {
  const offers = useLoad(() => api.get<Offer[]>("/supplier-offers", { resource_id: r.resource_id }), [r.resource_id]);
  const [v, setV] = useState<Record<string, string>>({ quantity: String(r.quantity) });
  const s = (k: string) => (e: { target: { value: string } } | string) => setV((o) => ({ ...o, [k]: typeof e === "string" ? e : e.target.value }));
  const chosen = offers.data?.find((o) => String(o.supplier_id) === v.supplier_id);
  return (
    <ActionForm submitLabel="Approve and create order" onCancel={onCancel}
      onSubmit={() => api.post<OrderRequest>(`/order-requests/${r.id}/approve`, {
        version: r.version, supplier_id: Number(v.supplier_id), quantity: Number(v.quantity),
        expected_date: v.expected_date || undefined, review_note: v.review_note || undefined,
      }).then(onDone)}>
      <p className="text-sm text-slate-600">
        {fmtNum(r.quantity)} {r.unit} {r.resource_name} for <b>{r.location_name}</b>{r.needed_by && <> · needed by {fmtDate(r.needed_by)}</>}
        {r.requested_by_name && <> · from {r.requested_by_name}</>}
      </p>
      <ErrorBox error={offers.error} />
      {offers.data && offers.data.length === 0 && (
        <div className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900">
          No supplier has a current offer for this resource. Add one under Suppliers &amp; Procurement first, or reject the request.
        </div>
      )}
      <Field label="Supplier (with a current offer)">
        <Select required value={v.supplier_id} onChange={s("supplier_id")} placeholder="Choose…"
          options={(offers.data ?? []).map((o) => ({ value: o.supplier_id, label: `${o.supplier_name} · ${fmtNum(o.unit_price, 2)} per ${r.unit} · ${o.lead_time_days} day(s)` }))} />
      </Field>
      <div className="grid grid-cols-2 gap-3">
        <Field label={`Quantity (${r.unit})`} hint={chosen && Number(v.quantity) < chosen.minimum_order_quantity ? `Below the supplier's minimum order (${chosen.minimum_order_quantity}).` : undefined}>
          <Input required type="number" min={1} value={v.quantity} onChange={s("quantity")} />
        </Field>
        <Field label="Expected date (optional)" hint={chosen ? `Default: today + ${chosen.lead_time_days} day(s).` : undefined}>
          <Input type="date" min={today()} value={v.expected_date ?? ""} onChange={s("expected_date")} />
        </Field>
      </div>
      <Field label="Note to the requester (optional)"><Input value={v.review_note ?? ""} onChange={s("review_note")} /></Field>
    </ActionForm>
  );
}

function RejectRequestForm({ r, onCancel, onDone }: { r: OrderRequest; onCancel: () => void; onDone: (r: OrderRequest) => void }) {
  const [note, setNote] = useState("");
  return (
    <ActionForm submitLabel="Reject" onCancel={onCancel}
      onSubmit={() => api.post<OrderRequest>(`/order-requests/${r.id}/reject`, { version: r.version, review_note: note }).then(onDone)}>
      <p className="text-sm text-slate-600">{fmtNum(r.quantity)} {r.unit} {r.resource_name} for {r.location_name}.</p>
      <Field label="Reason (sent to the requester)"><Input required minLength={3} value={note} onChange={(e) => setNote(e.target.value)} /></Field>
    </ActionForm>
  );
}
