import { useAuth } from "../api/auth";
import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import { useLookups } from "../api/lookups";
import type { Delivery, DeliveryStatus, Offer, PurchaseOrder, Supplier } from "../api/types";
import {
  ActionForm, Badge, Button, Card, ErrorBox, Field, Input, Loading, Modal, Select, StatusBadge, Table, Tabs, Td,
  fmtDate, fmtDateTime, fmtNum, label, today, useLoad,
} from "../components/ui";

type Lookups = ReturnType<typeof useLookups>;
type Tab = "deliveries" | "orders" | "suppliers";
type Values = Record<string, string>;

const num = (s: string | undefined) => (s === undefined || s === "" ? undefined : Number(s));
const setter = (setV: (f: (o: Values) => Values) => void) => (k: string) =>
  (e: { target: { value: string } } | string) => setV((o) => ({ ...o, [k]: typeof e === "string" ? e : e.target.value }));
const isMedicine = (lookups: Lookups, resourceId: number | string) =>
  lookups.resources.find((r) => String(r.id) === String(resourceId))?.category === "MEDICINE";

// Mirrors the backend's allowed manual status changes (receiving goes through /receive).
const NEXT_STATUS: Record<DeliveryStatus, DeliveryStatus[]> = {
  PENDING: ["IN_TRANSIT", "DELAYED", "CANCELLED"],
  IN_TRANSIT: ["PENDING", "DELAYED", "CANCELLED"],
  DELAYED: ["PENDING", "IN_TRANSIT", "CANCELLED"],
  RECEIVED: [],
  CANCELLED: [],
};

export default function ProcurementPage() {
  const [params, setParams] = useSearchParams();
  const tab = (params.get("tab") as Tab) ?? "deliveries";
  const lookups = useLookups();
  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold text-slate-900">Procurement</h1>
      <Tabs<Tab>
        tabs={[
          { id: "deliveries", label: "Expected deliveries" },
          { id: "orders", label: "Purchase orders" },
          { id: "suppliers", label: "Suppliers and offers" },
        ]}
        value={tab}
        onChange={(t) => setParams({ tab: t })}
      />
      {tab === "deliveries" && <DeliveriesTab lookups={lookups} />}
      {tab === "orders" && <OrdersTab lookups={lookups} />}
      {tab === "suppliers" && <SuppliersTab lookups={lookups} />}
    </div>
  );
}

/** Deliveries page of a local user: only deliveries to their own location, receive only. */
export function DeliveriesPage() {
  const lookups = useLookups();
  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold text-slate-900">Deliveries</h1>
      <DeliveriesTab lookups={lookups} />
    </div>
  );
}

// -------------------------------------------------------------- deliveries

function DeliveriesTab({ lookups }: { lookups: Lookups }) {
  const { isAdmin } = useAuth();
  const [f, setF] = useState<Values>({ status: "OPEN" });
  const set = (k: string) => (v: string) => setF((o) => ({ ...o, [k]: v }));
  const [dialog, setDialog] = useState<{ kind: "new" } | { kind: "receive"; d: Delivery } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const { data, error, loading, reload } = useLoad(
    () => api.get<Delivery[]>("/deliveries", {
      status: f.status === "OPEN" ? undefined : f.status, open_only: f.status === "OPEN" ? true : undefined,
      supplier_id: f.supplier_id, resource_id: f.resource_id, location_id: f.location_id,
    }),
    [f],
  );
  const changeStatus = (d: Delivery, status: string) => {
    setActionError(null);
    api.patch(`/deliveries/${d.id}`, { status }).then(reload).catch((e: Error) => setActionError(e.message));
  };
  const done = (msg: string) => { setDialog(null); setNotice(msg); reload(); };

  return (
    <Card title="Expected deliveries" actions={isAdmin && <Button small onClick={() => setDialog({ kind: "new" })}>New expected delivery</Button>}>
      <div className={`mb-3 grid gap-3 ${isAdmin ? "md:grid-cols-4" : "md:grid-cols-2"}`}>
        <Field label="Status">
          <Select value={f.status} onChange={set("status")} placeholder="All"
            options={[{ value: "OPEN", label: "Open (not received / cancelled)" }, ...["PENDING", "IN_TRANSIT", "DELAYED", "RECEIVED", "CANCELLED"].map((s) => ({ value: s, label: label(s) }))]} />
        </Field>
        {isAdmin && <Field label="Supplier"><Select value={f.supplier_id} onChange={set("supplier_id")} placeholder="All" options={lookups.supplierOptions} /></Field>}
        <Field label="Resource"><Select value={f.resource_id} onChange={set("resource_id")} placeholder="All" options={lookups.resourceOptions} /></Field>
        {isAdmin && <Field label="Destination"><Select value={f.location_id} onChange={set("location_id")} placeholder="All" options={lookups.locationOptions} /></Field>}
      </div>
      {notice && <div className="mb-3 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-800">{notice}</div>}
      <ErrorBox error={actionError ?? error} />
      <Loading loading={loading && !data} />
      {data && (
        <Table head={["#", "Resource", "Quantity", "Supplier", "Destination", "Expected", "Status", ""]} empty={data.length === 0}>
          {data.map((d) => {
            const open = d.status !== "RECEIVED" && d.status !== "CANCELLED";
            return (
              <tr key={d.id}>
                <Td className="text-xs text-slate-500">{d.id}{d.purchase_order_id && <div>PO #{d.purchase_order_id}</div>}</Td>
                <Td>{d.resource_name}</Td>
                <Td className="whitespace-nowrap">
                  {fmtNum(d.quantity)} {d.unit}
                  {d.received_quantity !== null && <div className="text-xs text-slate-500">received {fmtNum(d.received_quantity)}</div>}
                </Td>
                <Td>{d.supplier_name}</Td>
                <Td>{d.destination_location_name}</Td>
                <Td className="whitespace-nowrap">
                  {fmtDate(d.expected_date)}
                  {d.is_overdue && <div><Badge color="red">▲ Overdue</Badge></div>}
                  {d.actual_received_at && <div className="text-xs text-slate-500">arrived {fmtDateTime(d.actual_received_at)}</div>}
                </Td>
                <Td><StatusBadge status={d.status} /></Td>
                <Td className="whitespace-nowrap">
                  {open && (
                    <div className="flex flex-col items-start gap-1">
                      <Button small onClick={() => setDialog({ kind: "receive", d })}>Receive</Button>
                      {isAdmin && <select
                        aria-label="Change status"
                        className="rounded border border-slate-300 px-1 py-0.5 text-xs"
                        value=""
                        onChange={(e) => e.target.value && changeStatus(d, e.target.value)}
                      >
                        <option value="">Set status…</option>
                        {NEXT_STATUS[d.status].map((s) => <option key={s} value={s}>{label(s)}</option>)}
                      </select>}
                    </div>
                  )}
                </Td>
              </tr>
            );
          })}
        </Table>
      )}
      {dialog?.kind === "new" && (
        <Modal title="New expected delivery" onClose={() => setDialog(null)}>
          <DeliveryForm lookups={lookups} onCancel={() => setDialog(null)} onDone={() => done("Expected delivery recorded.")} />
        </Modal>
      )}
      {dialog?.kind === "receive" && (
        <Modal title={`Receive delivery #${dialog.d.id}`} onClose={() => setDialog(null)}>
          <ReceiveForm lookups={lookups} d={dialog.d} onCancel={() => setDialog(null)}
            onDone={(q) => done(`Received ${q} ${dialog.d.unit} of ${dialog.d.resource_name} into ${dialog.d.destination_location_name}; stock updated.`)} />
        </Modal>
      )}
    </Card>
  );
}

function DeliveryForm({ lookups, onCancel, onDone }: { lookups: Lookups; onCancel: () => void; onDone: () => void }) {
  const [v, setV] = useState<Values>({ status: "PENDING" });
  const s = setter(setV);
  return (
    <ActionForm
      submitLabel="Save"
      onCancel={onCancel}
      onSubmit={() => api.post("/deliveries", {
        supplier_id: num(v.supplier_id), resource_id: num(v.resource_id), destination_location_id: num(v.destination_location_id),
        quantity: num(v.quantity), expected_date: v.expected_date, status: v.status, note: v.note || undefined,
      }).then(onDone)}
    >
      <Field label="Supplier"><Select required value={v.supplier_id} onChange={s("supplier_id")} options={lookups.supplierOptions} placeholder="Choose…" /></Field>
      <Field label="Resource"><Select required value={v.resource_id} onChange={s("resource_id")} options={lookups.resourceOptions} placeholder="Choose…" /></Field>
      <Field label="Destination"><Select required value={v.destination_location_id} onChange={s("destination_location_id")} options={lookups.locationOptions} placeholder="Choose…" /></Field>
      <div className="grid grid-cols-3 gap-3">
        <Field label="Quantity"><Input required type="number" min={1} value={v.quantity ?? ""} onChange={s("quantity")} /></Field>
        <Field label="Expected date"><Input required type="date" value={v.expected_date ?? ""} onChange={s("expected_date")} /></Field>
        <Field label="Status"><Select value={v.status} onChange={s("status")} options={[{ value: "PENDING", label: "Pending" }, { value: "IN_TRANSIT", label: "In transit" }]} /></Field>
      </div>
      <Field label="Note"><Input value={v.note ?? ""} onChange={s("note")} /></Field>
    </ActionForm>
  );
}

function ReceiveForm({ lookups, d, onCancel, onDone }: {
  lookups: Lookups; d: Delivery; onCancel: () => void; onDone: (quantity: number) => void;
}) {
  const [v, setV] = useState<Values>({ received_quantity: String(d.quantity) });
  const s = setter(setV);
  const medicine = isMedicine(lookups, d.resource_id);
  const { isAdmin } = useAuth();
  return (
    <ActionForm
      submitLabel="Record receipt"
      onCancel={onCancel}
      onSubmit={() => api.post(`/deliveries/${d.id}/receive`, {
        received_quantity: num(v.received_quantity),
        batch_number: medicine ? v.batch_number : undefined,
        expiry_date: medicine ? v.expiry_date : undefined,
        unit_cost: v.unit_cost || undefined,
        note: v.note || undefined,
      }).then(() => onDone(Number(v.received_quantity)))}
    >
      <p className="text-sm text-slate-600">
        {d.resource_name} from {d.supplier_name} into <b>{d.destination_location_name}</b>; {fmtNum(d.quantity)} {d.unit} expected.
      </p>
      <div className="grid grid-cols-2 gap-3">
        <Field label={`Received quantity (${d.unit})`}><Input required type="number" min={1} value={v.received_quantity ?? ""} onChange={s("received_quantity")} /></Field>
        {isAdmin && <Field label="Unit cost (optional)" hint="Default: the purchase order price."><Input type="number" min={0} step="0.01" value={v.unit_cost ?? ""} onChange={s("unit_cost")} /></Field>}
      </div>
      {medicine && (
        <div className="grid grid-cols-2 gap-3">
          <Field label="Batch number"><Input required value={v.batch_number ?? ""} onChange={s("batch_number")} /></Field>
          <Field label="Expiry date"><Input required type="date" min={today()} value={v.expiry_date ?? ""} onChange={s("expiry_date")} /></Field>
        </div>
      )}
      <Field label="Note"><Input value={v.note ?? ""} onChange={s("note")} /></Field>
    </ActionForm>
  );
}

// ---------------------------------------------------------- purchase orders

function OrdersTab({ lookups }: { lookups: Lookups }) {
  const [status, setStatus] = useState("");
  const [creating, setCreating] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const { data, error, loading, reload } = useLoad(() => api.get<PurchaseOrder[]>("/procurement", { status }), [status]);
  const locationName = (id: number) => lookups.locations.find((l) => l.id === id)?.name ?? `#${id}`;

  return (
    <Card title="Purchase orders" actions={<Button small onClick={() => setCreating(true)}>New purchase order</Button>}>
      <div className="mb-3 max-w-xs">
        <Field label="Status">
          <Select value={status} onChange={setStatus} placeholder="All"
            options={["ORDERED", "PARTIALLY_RECEIVED", "RECEIVED", "CANCELLED"].map((s) => ({ value: s, label: label(s) }))} />
        </Field>
      </div>
      {notice && <div className="mb-3 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-800">{notice}</div>}
      <ErrorBox error={error} />
      <Loading loading={loading && !data} />
      {data && (
        <Table head={["PO", "Supplier", "Items", "Total", "Status", "Created"]} empty={data.length === 0}>
          {data.map((po) => (
            <tr key={po.id}>
              <Td className="font-medium">#{po.id}{po.recommendation_id && <div className="text-xs font-normal text-slate-500">from rec. #{po.recommendation_id}</div>}</Td>
              <Td>{po.supplier_name}</Td>
              <Td>
                {po.items.map((it) => (
                  <div key={it.id} className="text-sm">
                    {fmtNum(it.quantity)} {it.unit} {it.resource_name} → {locationName(it.destination_location_id)}
                    {it.unit_price !== null && <span className="text-xs text-slate-500"> @ {fmtNum(it.unit_price, 2)}</span>}
                    {it.deliveries.map((d) => (
                      <span key={d.id} className="ml-1"><StatusBadge status={d.status} /></span>
                    ))}
                  </div>
                ))}
              </Td>
              <Td className="whitespace-nowrap">{fmtNum(po.total_cost, 2)}</Td>
              <Td><StatusBadge status={po.status} /></Td>
              <Td className="whitespace-nowrap text-xs text-slate-500">{fmtDateTime(po.created_at)}</Td>
            </tr>
          ))}
        </Table>
      )}
      {creating && (
        <Modal title="New purchase order" onClose={() => setCreating(false)}>
          <OrderForm lookups={lookups} onCancel={() => setCreating(false)}
            onDone={(po) => { setCreating(false); setNotice(`Purchase order #${po.id} created with ${po.items.length} expected deliveries.`); reload(); }} />
        </Modal>
      )}
    </Card>
  );
}

type ItemDraft = { resource_id: string; destination_location_id: string; quantity: string; unit_price: string; expected_date: string };
const emptyItem = (): ItemDraft => ({ resource_id: "", destination_location_id: "", quantity: "", unit_price: "", expected_date: "" });

function OrderForm({ lookups, onCancel, onDone }: { lookups: Lookups; onCancel: () => void; onDone: (po: PurchaseOrder) => void }) {
  const [supplierId, setSupplierId] = useState("");
  const [note, setNote] = useState("");
  const [items, setItems] = useState<ItemDraft[]>([emptyItem()]);
  const setItem = (i: number, k: keyof ItemDraft, val: string) => setItems((xs) => xs.map((x, j) => (j === i ? { ...x, [k]: val } : x)));
  return (
    <ActionForm
      submitLabel="Create order"
      onCancel={onCancel}
      onSubmit={() => api.post<PurchaseOrder>("/procurement", {
        supplier_id: num(supplierId), note: note || undefined,
        items: items.map((it) => ({
          resource_id: num(it.resource_id), destination_location_id: num(it.destination_location_id), quantity: num(it.quantity),
          unit_price: it.unit_price || undefined, expected_date: it.expected_date || undefined,
        })),
      }).then(onDone)}
    >
      <Field label="Supplier"><Select required value={supplierId} onChange={setSupplierId} options={lookups.supplierOptions} placeholder="Choose…" /></Field>
      {items.map((it, i) => (
        <fieldset key={i} className="space-y-2 rounded-lg border border-slate-200 p-3">
          <legend className="px-1 text-xs font-medium text-slate-500">Item {i + 1}</legend>
          <Field label="Resource"><Select required value={it.resource_id} onChange={(v) => setItem(i, "resource_id", v)} options={lookups.resourceOptions} placeholder="Choose…" /></Field>
          <Field label="Deliver to"><Select required value={it.destination_location_id} onChange={(v) => setItem(i, "destination_location_id", v)} options={lookups.locationOptions} placeholder="Choose…" /></Field>
          <div className="grid grid-cols-3 gap-2">
            <Field label="Quantity"><Input required type="number" min={1} value={it.quantity} onChange={(e) => setItem(i, "quantity", e.target.value)} /></Field>
            <Field label="Unit price"><Input type="number" min={0} step="0.01" placeholder="offer" value={it.unit_price} onChange={(e) => setItem(i, "unit_price", e.target.value)} /></Field>
            <Field label="Expected"><Input type="date" value={it.expected_date} onChange={(e) => setItem(i, "expected_date", e.target.value)} /></Field>
          </div>
          {items.length > 1 && <Button small variant="ghost" onClick={() => setItems((xs) => xs.filter((_, j) => j !== i))}>Remove item</Button>}
        </fieldset>
      ))}
      <Button small variant="secondary" onClick={() => setItems((xs) => [...xs, emptyItem()])}>Add item</Button>
      <p className="text-xs text-slate-500">Empty price and date default to the supplier's current offer (price, today + lead time).</p>
      <Field label="Note"><Input value={note} onChange={(e) => setNote(e.target.value)} /></Field>
    </ActionForm>
  );
}

// ------------------------------------------------------ suppliers and offers

type RemoveTarget = { kind: "supplier"; supplier: Supplier } | { kind: "offer"; offer: Offer };

function SuppliersTab({ lookups }: { lookups: Lookups }) {
  const [dialog, setDialog] = useState<"supplier" | "offer" | null>(null);
  const [removing, setRemoving] = useState<RemoveTarget | null>(null);
  const [resourceId, setResourceId] = useState("");
  const [supplierId, setSupplierId] = useState("");
  const [history, setHistory] = useState(false);
  const [showRemoved, setShowRemoved] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const suppliers = useLoad(
    () => api.get<Supplier[]>("/suppliers", { include_removed: showRemoved || undefined }),
    [showRemoved, lookups.suppliers],
  );
  const offers = useLoad(
    () => api.get<Offer[]>("/supplier-offers", {
      resource_id: resourceId, supplier_id: supplierId, current_only: !history, include_removed_suppliers: history || undefined,
    }),
    [resourceId, supplierId, history, lookups.suppliers],
  );
  const resourceName = (id: number) => lookups.resources.find((r) => r.id === id)?.name ?? `#${id}`;
  const restore = (s: Supplier) => {
    setActionError(null);
    api.post(`/suppliers/${s.id}/restore`).then(() => lookups.refresh()).catch((e: Error) => setActionError(e.message));
  };

  return (
    <div className="space-y-3">
    <p className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-600">
      ⓘ Suppliers and offers are entered manually here; they are not fetched from any external source or supplier system.
      Keep prices, lead times and availability up to date, because recommendations and purchase orders use the current offer.
    </p>
    <ErrorBox error={actionError} />
    <div className="grid gap-4 xl:grid-cols-5">
      <Card className="xl:col-span-2" title="Suppliers" actions={<Button small onClick={() => setDialog("supplier")}>New supplier</Button>}>
        <label className="mb-2 flex items-center gap-2 text-sm text-slate-700">
          <input type="checkbox" checked={showRemoved} onChange={(e) => setShowRemoved(e.target.checked)} /> Show removed suppliers
        </label>
        <ErrorBox error={suppliers.error} />
        {suppliers.data && (
          <Table head={["Name", "Contact", "Tax ID", ""]} empty={suppliers.data.length === 0}>
            {suppliers.data.map((s) => (
              <tr key={s.id} className={s.is_active ? "" : "text-slate-400"}>
                <Td className="font-medium">{s.name}{!s.is_active && <> <Badge>removed</Badge></>}<div className="text-xs font-normal text-slate-500">{s.address}</div></Td>
                <Td className="text-xs">{s.email}<div>{s.phone}</div></Td>
                <Td className="text-xs">{s.tax_id ?? "—"}</Td>
                <Td>
                  {s.is_active
                    ? <Button small variant="danger" onClick={() => setRemoving({ kind: "supplier", supplier: s })}>Remove</Button>
                    : <Button small variant="secondary" onClick={() => restore(s)}>Restore</Button>}
                </Td>
              </tr>
            ))}
          </Table>
        )}
      </Card>
      <Card className="xl:col-span-3" title="Offers" actions={<Button small onClick={() => setDialog("offer")}>New offer</Button>}>
        <div className="mb-3 grid items-end gap-3 md:grid-cols-3">
          <Field label="Resource"><Select value={resourceId} onChange={setResourceId} placeholder="All" options={lookups.resourceOptions} /></Field>
          <Field label="Supplier"><Select value={supplierId} onChange={setSupplierId} placeholder="All" options={lookups.supplierOptions} /></Field>
          <label className="flex items-center gap-2 pb-2 text-sm text-slate-700">
            <input type="checkbox" checked={history} onChange={(e) => setHistory(e.target.checked)} /> Include older and removed offers
          </label>
        </div>
        <ErrorBox error={offers.error} />
        <Loading loading={offers.loading && !offers.data} />
        {offers.data && (
          <Table head={["Resource", "Supplier", "Unit price", "Lead time", "Min. order", "Available", "Updated", ""]} empty={offers.data.length === 0}>
            {offers.data.map((o) => (
              <tr key={o.id} className={o.is_current ? "" : "text-slate-400"}>
                <Td>{resourceName(o.resource_id)}</Td>
                <Td>
                  {o.supplier_name}
                  {o.withdrawn_at ? <> <Badge title={`Removed ${fmtDateTime(o.withdrawn_at)}`}>removed</Badge></> : !o.is_current && <> <Badge>old</Badge></>}
                </Td>
                <Td className="font-medium">{fmtNum(o.unit_price, 2)}</Td>
                <Td>{o.lead_time_days} days</Td>
                <Td>{fmtNum(o.minimum_order_quantity)}</Td>
                <Td>{o.available_quantity === null ? "not stated" : fmtNum(o.available_quantity)}</Td>
                <Td className="whitespace-nowrap text-xs">{fmtDateTime(o.last_updated_at)}</Td>
                <Td>{o.is_current && <Button small variant="danger" onClick={() => setRemoving({ kind: "offer", offer: o })}>Remove</Button>}</Td>
              </tr>
            ))}
          </Table>
        )}
      </Card>
      {dialog === "supplier" && (
        <Modal title="New supplier" onClose={() => setDialog(null)}>
          <SupplierForm onCancel={() => setDialog(null)} onDone={() => { setDialog(null); lookups.refresh(); }} />
        </Modal>
      )}
      {dialog === "offer" && (
        <Modal title="New offer" onClose={() => setDialog(null)}>
          <OfferForm lookups={lookups} onCancel={() => setDialog(null)} onDone={() => { setDialog(null); offers.reload(); }} />
        </Modal>
      )}
      {removing && (
        <Modal title={removing.kind === "supplier" ? `Remove supplier ${removing.supplier.name}?` : "Remove offer?"} onClose={() => setRemoving(null)}>
          <ActionForm
            submitLabel="Remove"
            onCancel={() => setRemoving(null)}
            onSubmit={() => (removing.kind === "supplier"
              ? api.del(`/suppliers/${removing.supplier.id}`)
              : api.del(`/supplier-offers/${removing.offer.id}`)
            ).then(() => { setRemoving(null); lookups.refresh(); offers.reload(); })}
          >
            <p className="text-sm text-slate-700">
              {removing.kind === "supplier"
                ? "The supplier disappears from lists, forms and planning. Its past orders, deliveries, batches and offers stay in the history, and you can restore it later. Not possible while it has open orders or deliveries."
                : `${resourceName(removing.offer.resource_id)} from ${removing.offer.supplier_name} at ${fmtNum(removing.offer.unit_price, 2)}: the offer stops being used for recommendations and orders, but stays in the history. To offer it again, enter a new offer.`}
            </p>
          </ActionForm>
        </Modal>
      )}
    </div>
    </div>
  );
}

function SupplierForm({ onCancel, onDone }: { onCancel: () => void; onDone: () => void }) {
  const [v, setV] = useState<Values>({});
  const s = setter(setV);
  return (
    <ActionForm
      submitLabel="Create supplier"
      onCancel={onCancel}
      onSubmit={() => api.post("/suppliers", {
        name: v.name, tax_id: v.tax_id || undefined, email: v.email || undefined, phone: v.phone || undefined, address: v.address || undefined,
      }).then(onDone)}
    >
      <Field label="Name"><Input required value={v.name ?? ""} onChange={s("name")} /></Field>
      <div className="grid grid-cols-2 gap-3">
        <Field label="Tax ID"><Input value={v.tax_id ?? ""} onChange={s("tax_id")} /></Field>
        <Field label="Phone"><Input value={v.phone ?? ""} onChange={s("phone")} /></Field>
      </div>
      <Field label="Email"><Input type="email" value={v.email ?? ""} onChange={s("email")} /></Field>
      <Field label="Address"><Input value={v.address ?? ""} onChange={s("address")} /></Field>
    </ActionForm>
  );
}

function OfferForm({ lookups, onCancel, onDone }: { lookups: Lookups; onCancel: () => void; onDone: () => void }) {
  const [v, setV] = useState<Values>({ minimum_order_quantity: "1" });
  const s = setter(setV);
  return (
    <ActionForm
      submitLabel="Save offer"
      onCancel={onCancel}
      onSubmit={() => api.post("/supplier-offers", {
        supplier_id: num(v.supplier_id), resource_id: num(v.resource_id), unit_price: v.unit_price,
        lead_time_days: num(v.lead_time_days), minimum_order_quantity: num(v.minimum_order_quantity),
        available_quantity: num(v.available_quantity),
      }).then(onDone)}
    >
      <p className="text-xs text-slate-500">A new offer replaces the supplier's current offer for that resource; older offers are kept as history.</p>
      <Field label="Supplier"><Select required value={v.supplier_id} onChange={s("supplier_id")} options={lookups.supplierOptions} placeholder="Choose…" /></Field>
      <Field label="Resource"><Select required value={v.resource_id} onChange={s("resource_id")} options={lookups.resourceOptions} placeholder="Choose…" /></Field>
      <div className="grid grid-cols-2 gap-3">
        <Field label="Unit price"><Input required type="number" min={0} step="0.01" value={v.unit_price ?? ""} onChange={s("unit_price")} /></Field>
        <Field label="Lead time (days)"><Input required type="number" min={0} max={365} value={v.lead_time_days ?? ""} onChange={s("lead_time_days")} /></Field>
        <Field label="Minimum order"><Input required type="number" min={1} value={v.minimum_order_quantity ?? ""} onChange={s("minimum_order_quantity")} /></Field>
        <Field label="Available (optional)"><Input type="number" min={0} value={v.available_quantity ?? ""} onChange={s("available_quantity")} /></Field>
      </div>
    </ActionForm>
  );
}
