import { useAuth } from "../api/auth";
import { Fragment, useEffect, useState } from "react";
import { api } from "../api/client";
import { useLookups } from "../api/lookups";
import type { Balance, Category, ExpiringItem, Movement, OperationResult, Resource, ResourceSummary } from "../api/types";
import { WriteOffExpiredDialog, writeOffNotice, type WriteOffScope } from "../components/WriteOffExpired";
import {
  ActionForm, Badge, Button, Card, ErrorBox, Field, Input, Loading, Modal, Select, Table, Tabs, Td,
  fmtDate, fmtDateTime, fmtNum, label, today, useLoad,
} from "../components/ui";

type Tab = "stock" | "movements" | "expiring";
type Action = "receipt" | "consumption" | "transfer" | "adjustment" | null;

const CATEGORY_OPTIONS = [
  { value: "MEDICINE", label: "Medicines" },
  { value: "MEDICAL_EQUIPMENT", label: "Medical equipment" },
];

export default function InventoryPage() {
  const lookups = useLookups();
  const { isAdmin } = useAuth();
  const [tab, setTab] = useState<Tab>("stock");
  const [action, setAction] = useState<Action>(null);
  const [version, setVersion] = useState(0);
  const [lastResult, setLastResult] = useState<OperationResult | null>(null);

  const done = (r: OperationResult) => {
    setLastResult(r);
    setAction(null);
    setVersion((v) => v + 1);
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-xl font-semibold text-slate-900">Inventory</h1>
        <div className="flex flex-wrap gap-2">
          {isAdmin && <Button onClick={() => setAction("receipt")}>Record receipt</Button>}
          <Button variant={isAdmin ? "secondary" : "primary"} onClick={() => setAction("consumption")}>Record consumption</Button>
          {isAdmin && <Button variant="secondary" onClick={() => setAction("transfer")}>Transfer</Button>}
          <Button variant="secondary" onClick={() => setAction("adjustment")}>Adjustment</Button>
        </div>
      </div>

      {lastResult && (
        <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-900">
          Saved: {lastResult.movements.map((m) => `${label(m.movement_type)} ${m.quantity > 0 ? "+" : ""}${m.quantity} ${m.resource_name}${m.batch_number ? ` (batch ${m.batch_number})` : ""} at ${m.location_name}`).join("; ")}.
          <button className="ml-2 underline" onClick={() => setLastResult(null)}>Dismiss</button>
        </div>
      )}

      <Tabs<Tab>
        value={tab}
        onChange={setTab}
        tabs={[{ id: "stock", label: "Current stock" }, { id: "movements", label: "History" }, { id: "expiring", label: "Expiry" }]}
      />
      {tab === "stock" && <StockTab lookups={lookups} version={version} />}
      {tab === "movements" && <MovementTable lookups={lookups} version={version} />}
      {tab === "expiring" && <ExpiringTable lookups={lookups} version={version} onChanged={() => setVersion((v) => v + 1)} />}

      {action && (
        <Modal title={{ receipt: "Record receipt", consumption: "Record consumption", transfer: "Transfer between locations", adjustment: "Stock adjustment" }[action]} onClose={() => setAction(null)}>
          {action === "receipt" && <ReceiptForm lookups={lookups} onDone={done} />}
          {action === "consumption" && <ConsumptionForm lookups={lookups} onDone={done} />}
          {action === "transfer" && <TransferForm lookups={lookups} onDone={done} />}
          {action === "adjustment" && <AdjustmentForm lookups={lookups} onDone={done} />}
        </Modal>
      )}
    </div>
  );
}

type Lookups = ReturnType<typeof useLookups>;

function Filters({ lookups, f, set, withSearch = true, searchPlaceholder = "Search name, code or batch…" }: {
  lookups: Lookups; f: Record<string, string>; set: (k: string, v: string) => void; withSearch?: boolean; searchPlaceholder?: string;
}) {
  return (
    <div className="mb-3 grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
      {withSearch && <Input placeholder={searchPlaceholder} value={f.search ?? ""} onChange={(e) => set("search", e.target.value)} />}
      <Select value={f.category} onChange={(v) => set("category", v)} options={CATEGORY_OPTIONS} placeholder="All categories" />
      <LocationFilter value={f.location_id} onChange={(v) => set("location_id", v)} options={lookups.locationOptions} />
      <Select value={f.resource_id} onChange={(v) => set("resource_id", v)} options={lookups.resourceOptions} placeholder="All resources" />
    </div>
  );
}

function useFilters() {
  const [f, setF] = useState<Record<string, string>>({});
  return { f, set: (k: string, v: string) => setF((old) => ({ ...old, [k]: v })) };
}

type StockView = "resource" | "batch";

function StockTab({ lookups, version }: { lookups: Lookups; version: number }) {
  const { f, set } = useFilters();
  const [view, setView] = useState<StockView>("resource");
  return (
    <Card>
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <div className="inline-flex rounded-lg border border-slate-300 p-0.5 text-sm" role="group" aria-label="Stock view">
          {([["resource", "Totals by resource"], ["batch", "By location and batch"]] as [StockView, string][]).map(([id, text]) => (
            <button key={id} onClick={() => setView(id)} aria-pressed={view === id}
              className={`rounded-md px-3 py-1 font-medium ${view === id ? "bg-blue-600 text-white" : "text-slate-600 hover:bg-slate-50"}`}>
              {text}
            </button>
          ))}
        </div>
      </div>
      <Filters lookups={lookups} f={f} set={set} searchPlaceholder={view === "resource" ? "Search name or code…" : undefined} />
      {view === "resource"
        ? <ResourceTotals f={f} version={version} onShowBatches={(rid) => { set("resource_id", String(rid)); setView("batch"); }} />
        : <BatchTable f={f} version={version} />}
    </Card>
  );
}

function ResourceTotals({ f, version, onShowBatches }: {
  f: Record<string, string>; version: number; onShowBatches: (resourceId: number) => void;
}) {
  const [open, setOpen] = useState<Set<number>>(new Set());
  const { isAdmin } = useAuth();
  const toggle = (id: number) => setOpen((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });
  const { data, error, loading } = useLoad(
    () => api.get<ResourceSummary[]>("/inventory/summary", { location_id: f.location_id, category: f.category, resource_id: f.resource_id, search: f.search }),
    [f.location_id, f.category, f.resource_id, f.search, version],
  );
  return (
    <>
      <ErrorBox error={error} />
      <Loading loading={loading && !data} />
      {data && (
        <Table head={["", "Resource", "Category", "Total", "Usable", "Locations", "Batches", "Next expiry"]} empty={data.length === 0}>
          {data.map((r) => (
            <Fragment key={r.resource_id}>
              <tr className={r.total_quantity === 0 ? "text-slate-400" : ""}>
                <Td>
                  {r.locations.length > 0 && (
                    <button onClick={() => toggle(r.resource_id)} aria-expanded={open.has(r.resource_id)}
                      aria-label={`Show locations of ${r.resource_name}`} className="w-5 text-slate-500 hover:text-slate-900">
                      {open.has(r.resource_id) ? "▾" : "▸"}
                    </button>
                  )}
                </Td>
                <Td className="font-medium">{r.resource_name}<div className="text-xs font-normal text-slate-500">{r.resource_code}</div></Td>
                <Td>{label(r.category)}</Td>
                <Td className="whitespace-nowrap text-base font-semibold text-slate-900">{fmtNum(r.total_quantity)} <span className="text-xs font-normal text-slate-500">{r.unit}</span></Td>
                <Td className="whitespace-nowrap">
                  {fmtNum(r.usable_available)}
                  {r.total_reserved > 0 && <div className="text-xs text-slate-500">{fmtNum(r.total_reserved)} reserved</div>}
                  {r.expired_quantity > 0 && <div><Badge color="red">{fmtNum(r.expired_quantity)} expired</Badge></div>}
                </Td>
                <Td>{r.location_count}</Td>
                <Td>{r.category === "MEDICINE" ? r.batch_count : <span className="text-xs text-slate-400">not batch-tracked</span>}</Td>
                <Td className="whitespace-nowrap">{fmtDate(r.nearest_expiry)}</Td>
              </tr>
              {open.has(r.resource_id) && r.locations.map((l) => (
                <tr key={`${r.resource_id}-${l.location_id}`} className="bg-slate-50 text-sm">
                  <Td />
                  <Td className="pl-6 text-slate-600">↳ {l.location_name}</Td>
                  <Td />
                  <Td className="whitespace-nowrap">{fmtNum(l.quantity)} <span className="text-xs text-slate-500">{r.unit}</span></Td>
                  <Td className="whitespace-nowrap">
                    {fmtNum(l.available_quantity - l.expired_quantity)}
                    {l.expired_quantity > 0 && <div><Badge color="red">{fmtNum(l.expired_quantity)} expired</Badge></div>}
                  </Td>
                  <Td />
                  <Td>{r.category === "MEDICINE" ? l.batch_count : ""}</Td>
                  <Td className="whitespace-nowrap">{fmtDate(l.nearest_expiry)}</Td>
                </tr>
              ))}
              {open.has(r.resource_id) && (
                <tr className="bg-slate-50"><Td /><td colSpan={7} className="px-2 pb-2 pl-6"><Button small variant="ghost" onClick={() => onShowBatches(r.resource_id)}>Show each batch of {r.resource_name} →</Button></td></tr>
              )}
            </Fragment>
          ))}
        </Table>
      )}
      <p className="mt-2 text-xs text-slate-500">Usable = available stock without expired batches.{isAdmin ? " Totals cover all locations unless a location is selected." : ""}</p>
    </>
  );
}

function BatchTable({ f, version }: { f: Record<string, string>; version: number }) {
  const { data, error, loading } = useLoad(() => api.get<Balance[]>("/inventory", { ...f, limit: 500 }), [JSON.stringify(f), version]);
  return (
    <>
      <ErrorBox error={error} />
      <Loading loading={loading && !data} />
      {data && (
        <Table head={["Resource", "Category", "Location", "Quantity", "Available", "Batch", "Expiry"]} empty={data.length === 0}>
          {data.map((b) => (
            <tr key={b.id}>
              <Td className="font-medium">{b.resource_name}<div className="text-xs text-slate-500">{b.resource_code}</div></Td>
              <Td>{label(b.category)}</Td>
              <Td>{b.location_name}</Td>
              <Td>{fmtNum(b.quantity)} <span className="text-xs text-slate-500">{b.unit}</span></Td>
              <Td>{fmtNum(b.available_quantity)}{b.reserved_quantity > 0 && <div className="text-xs text-slate-500">{b.reserved_quantity} reserved</div>}</Td>
              <Td className="whitespace-nowrap">
                {b.batch_number ?? <span className="text-slate-400">no batch</span>}
                {b.use_first && <div><Badge color="green" title="Earliest expiry at this location: automatic consumption takes this batch first">↓ Use first</Badge></div>}
              </Td>
              <Td>{fmtDate(b.expiry_date)} {b.is_expired && <Badge color="red">Expired</Badge>}</Td>
            </tr>
          ))}
        </Table>
      )}
      <p className="mt-2 text-xs text-slate-500">
        <Badge color="green">↓ Use first</Badge> marks the batch that expires first at a location (first expiry, first out).
        Recording consumption or a transfer without choosing a batch takes it automatically; expired batches are never used.
      </p>
    </>
  );
}

function MovementTable({ lookups, version }: { lookups: Lookups; version: number }) {
  const { f, set } = useFilters();
  const { data, error } = useLoad(() => api.get<Movement[]>("/inventory/movements", { ...f, limit: 200 }), [JSON.stringify(f), version]);
  return (
    <Card>
      <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
        <Select value={f.movement_type} onChange={(v) => set("movement_type", v)} placeholder="All movement types"
          options={["RECEIPT", "CONSUMPTION", "TRANSFER_IN", "TRANSFER_OUT", "ADJUSTMENT", "RETURN"].map((t) => ({ value: t, label: label(t) }))} />
        <LocationFilter value={f.location_id} onChange={(v) => set("location_id", v)} options={lookups.locationOptions} />
        <Select value={f.resource_id} onChange={(v) => set("resource_id", v)} options={lookups.resourceOptions} placeholder="All resources" />
        <Input type="date" value={f.date_from ?? ""} onChange={(e) => set("date_from", e.target.value)} title="From date" />
      </div>
      <div className="mt-3" />
      <ErrorBox error={error} />
      {data && (
        <Table head={["When", "Type", "Resource", "Batch", "Location", "Qty", "Reference", "Note", "By"]} empty={data.length === 0}>
          {data.map((m) => (
            <tr key={m.id}>
              <Td className="whitespace-nowrap text-slate-500">{fmtDateTime(m.created_at)}</Td>
              <Td><Badge>{label(m.movement_type)}</Badge></Td>
              <Td>{m.resource_name}</Td>
              <Td>{m.batch_number ?? "—"}</Td>
              <Td>{m.location_name}</Td>
              <Td className={m.quantity < 0 ? "text-red-700" : "text-emerald-700"}>{m.quantity > 0 ? "+" : ""}{fmtNum(m.quantity)}</Td>
              <Td className="text-xs text-slate-500">{m.reference_type ? `${label(m.reference_type)}${m.reference_id ? ` #${m.reference_id}` : ""}` : ""}{m.document_number ? ` ${m.document_number}` : ""}</Td>
              <Td className="text-xs text-slate-500">{m.note}</Td>
              <Td className="whitespace-nowrap text-xs text-slate-500">{m.created_by_name ?? "—"}</Td>
            </tr>
          ))}
        </Table>
      )}
    </Card>
  );
}

function ExpiringTable({ lookups, version, onChanged }: { lookups: Lookups; version: number; onChanged: () => void }) {
  const { f, set } = useFilters();
  const [days, setDays] = useState("90");
  const [writeOff, setWriteOff] = useState<WriteOffScope | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const { data, error } = useLoad(() => api.get<ExpiringItem[]>("/inventory/expiring", { ...f, days }), [JSON.stringify(f), days, version]);
  const location = f.location_id ? Number(f.location_id) : undefined;
  const anyExpired = (data ?? []).some((e) => e.is_expired);
  return (
    <Card
      title="Expiry"
      actions={anyExpired && (
        <Button small variant="danger" onClick={() => setWriteOff({ location_id: location })}
          title="Set the unreserved stock of every expired batch shown to 0 (adjustment, not consumption). You confirm the list first.">
          Write off all expired…
        </Button>
      )}
    >
      {notice && <div className="mb-3 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-800">{notice}</div>}
      <div className="mb-3 grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
        <Select value={days} onChange={setDays} options={[30, 60, 90, 180, 365].map((d) => ({ value: String(d), label: `Expiring within ${d} days` }))} />
        <Select value={f.category} onChange={(v) => set("category", v)} options={CATEGORY_OPTIONS} placeholder="All categories" />
        <LocationFilter value={f.location_id} onChange={(v) => set("location_id", v)} options={lookups.locationOptions} />
      </div>
      <ErrorBox error={error} />
      {data && (
        <Table head={["Resource", "Batch", "Location", "Quantity", "Expiry", "", ""]} empty={data.length === 0}>
          {data.map((e) => (
            <tr key={e.id}>
              <Td className="font-medium">{e.resource_name}</Td>
              <Td>{e.batch_number}</Td>
              <Td>{e.location_name}</Td>
              <Td>{fmtNum(e.quantity)} {e.unit}</Td>
              <Td>{fmtDate(e.expiry_date)}</Td>
              <Td>{e.is_expired ? <Badge color="red">Expired {-e.days_to_expiry} days ago</Badge> : <Badge color={e.days_to_expiry <= 30 ? "amber" : "gray"}>in {e.days_to_expiry} days</Badge>}</Td>
              <Td>
                {e.is_expired && e.batch_id != null && (
                  <Button small variant="secondary" onClick={() => setWriteOff({ location_id: e.location_id, batch_ids: [e.batch_id!] })}>Write off</Button>
                )}
              </Td>
            </tr>
          ))}
        </Table>
      )}
      {writeOff && (
        <WriteOffExpiredDialog scope={writeOff} onClose={() => setWriteOff(null)}
          onDone={(r) => { setWriteOff(null); setNotice(writeOffNotice(r)); onChanged(); }} />
      )}
    </Card>
  );
}

// ------------------------------------------------------------------- forms

const num = (s: string) => (s === "" ? undefined : Number(s));

function usesBatches(resources: Resource[], id: string): boolean {
  const r = resources.find((x) => String(x.id) === id);
  return (r?.category as Category | undefined) === "MEDICINE";
}

function BatchSelect({ resourceId, locationId, value, onChange, warnFefo = false }: {
  resourceId: string; locationId: string; value: string; onChange: (v: string) => void; warnFefo?: boolean;
}) {
  const { data } = useLoad(
    () => (resourceId && locationId ? api.get<Balance[]>("/inventory", { resource_id: resourceId, location_id: locationId }) : Promise.resolve([])),
    [resourceId, locationId],
  );
  const batches = (data ?? []).filter((b) => b.batch_id);
  const fefo = batches.find((b) => b.use_first);
  const chosen = batches.find((b) => String(b.batch_id) === value);
  const skipsEarlier = warnFefo && fefo && chosen && chosen.batch_id !== fefo.batch_id && !chosen.is_expired;
  return (
    <>
      <Select value={value} onChange={onChange} placeholder="Automatic (first expiry, first out)"
        options={batches.map((b) => ({
          value: b.batch_id!,
          label: `${b.batch_number} – exp. ${fmtDate(b.expiry_date)} – ${b.available_quantity} available${b.is_expired ? " (EXPIRED)" : ""}${b.use_first ? " – use first" : ""}`,
        }))} />
      {skipsEarlier && (
        <p className="mt-1 rounded-md bg-amber-50 px-2 py-1 text-xs text-amber-800" role="status">
          Batch {fefo.batch_number} expires earlier ({fmtDate(fefo.expiry_date)}). Using it first avoids waste; you can still continue with {chosen.batch_number}.
        </p>
      )}
    </>
  );
}

function ReceiptForm({ lookups, onDone }: { lookups: Lookups; onDone: (r: OperationResult) => void }) {
  const [v, setV] = useState<Record<string, string>>({});
  const s = (k: string) => (e: { target: { value: string } } | string) => setV((o) => ({ ...o, [k]: typeof e === "string" ? e : e.target.value }));
  const batched = usesBatches(lookups.resources, v.resource_id ?? "");
  return (
    <ActionForm
      submitLabel="Record receipt"
      onSubmit={() => api.post<OperationResult>("/inventory/receipts", {
        resource_id: num(v.resource_id ?? ""), location_id: num(v.location_id ?? ""), quantity: num(v.quantity ?? ""),
        batch_number: batched ? v.batch_number || undefined : undefined,
        expiry_date: batched ? v.expiry_date || undefined : undefined,
        supplier_id: num(v.supplier_id ?? ""), unit_cost: v.unit_cost || undefined,
        document_number: v.document_number || undefined, note: v.note || undefined,
      }).then(onDone)}
    >
      <Field label="Resource"><Select required value={v.resource_id} onChange={s("resource_id")} options={lookups.resourceOptions.filter((o) => lookups.resources.find((r) => r.id === o.value)?.is_active)} placeholder="Choose…" /></Field>
      <LocationField value={v.location_id} onChange={s("location_id")} lookups={lookups} />
      <div className="grid grid-cols-2 gap-3">
        <Field label="Quantity"><Input required type="number" min={1} value={v.quantity ?? ""} onChange={s("quantity")} /></Field>
        <Field label="Unit cost (optional)"><Input type="number" min={0} step="0.01" value={v.unit_cost ?? ""} onChange={s("unit_cost")} /></Field>
      </div>
      {batched && (
        <div className="grid grid-cols-2 gap-3">
          <Field label="Batch number"><Input required value={v.batch_number ?? ""} onChange={s("batch_number")} /></Field>
          <Field label="Expiry date"><Input required type="date" value={v.expiry_date ?? ""} onChange={s("expiry_date")} /></Field>
        </div>
      )}
      <Field label="Supplier (optional)"><Select value={v.supplier_id} onChange={s("supplier_id")} options={lookups.supplierOptions} placeholder="—" /></Field>
      <Field label="Delivery note number (optional)" hint="Used to block recording the same delivery note twice."><Input value={v.document_number ?? ""} onChange={s("document_number")} /></Field>
      <Field label="Note"><Input value={v.note ?? ""} onChange={s("note")} /></Field>
    </ActionForm>
  );
}

/** A local user has exactly one location: preselect it. */
function ownLocation(lookups: Lookups): Record<string, string> {
  return lookups.locations.length === 1 ? { location_id: String(lookups.locations[0].id) } : {};
}

function ConsumptionForm({ lookups, onDone }: { lookups: Lookups; onDone: (r: OperationResult) => void }) {
  const [v, setV] = useState<Record<string, string>>({ consumption_date: today(), ...ownLocation(lookups) });
  const s = (k: string) => (e: { target: { value: string } } | string) => setV((o) => ({ ...o, [k]: typeof e === "string" ? e : e.target.value }));
  return (
    <ActionForm
      submitLabel="Record consumption"
      onSubmit={() => api.post<OperationResult>("/inventory/consumption", {
        resource_id: num(v.resource_id ?? ""), location_id: num(v.location_id ?? ""), quantity: num(v.quantity ?? ""),
        batch_id: num(v.batch_id ?? ""), consumption_date: v.consumption_date || undefined, note: v.note || undefined,
      }).then(onDone)}
    >
      <Field label="Resource"><Select required value={v.resource_id} onChange={s("resource_id")} options={lookups.resourceOptions} placeholder="Choose…" /></Field>
      <LocationField value={v.location_id} onChange={s("location_id")} lookups={lookups} />
      <div className="grid grid-cols-2 gap-3">
        <Field label="Quantity"><Input required type="number" min={1} value={v.quantity ?? ""} onChange={s("quantity")} /></Field>
        <Field label="Date"><Input type="date" max={today()} value={v.consumption_date ?? ""} onChange={s("consumption_date")} /></Field>
      </div>
      {usesBatches(lookups.resources, v.resource_id ?? "") && (
        <Field label="Batch"><BatchSelect warnFefo resourceId={v.resource_id ?? ""} locationId={v.location_id ?? ""} value={v.batch_id ?? ""} onChange={s("batch_id")} /></Field>
      )}
      <Field label="Note"><Input value={v.note ?? ""} onChange={s("note")} /></Field>
    </ActionForm>
  );
}

export function TransferForm({ lookups, onDone, initial }: {
  lookups: Lookups; onDone: (r: OperationResult) => void; initial?: Record<string, string>;
}) {
  const [v, setV] = useState<Record<string, string>>(initial ?? {});
  const s = (k: string) => (e: { target: { value: string } } | string) => setV((o) => ({ ...o, [k]: typeof e === "string" ? e : e.target.value }));
  const fromRec = Boolean(initial?.recommendation_id);
  return (
    <ActionForm
      submitLabel="Transfer"
      onSubmit={() => api.post<OperationResult>("/inventory/transfers", {
        resource_id: num(v.resource_id ?? ""), from_location_id: num(v.from_location_id ?? ""),
        to_location_id: num(v.to_location_id ?? ""), quantity: num(v.quantity ?? ""), batch_id: num(v.batch_id ?? ""),
        recommendation_id: num(v.recommendation_id ?? ""), note: v.note || undefined,
      }).then(onDone)}
    >
      {fromRec && <p className="text-sm text-slate-600">Executes accepted recommendation #{v.recommendation_id}.</p>}
      <Field label="Resource"><Select required value={v.resource_id} onChange={s("resource_id")} options={lookups.resourceOptions} placeholder="Choose…" /></Field>
      <div className="grid grid-cols-2 gap-3">
        <Field label="From"><Select required value={v.from_location_id} onChange={s("from_location_id")} options={lookups.locationOptions} placeholder="Choose…" /></Field>
        <Field label="To"><Select required value={v.to_location_id} onChange={s("to_location_id")} options={lookups.locationOptions} placeholder="Choose…" /></Field>
      </div>
      <Field label="Quantity"><Input required type="number" min={1} value={v.quantity ?? ""} onChange={s("quantity")} /></Field>
      {usesBatches(lookups.resources, v.resource_id ?? "") && (
        <Field label="Batch"><BatchSelect warnFefo resourceId={v.resource_id ?? ""} locationId={v.from_location_id ?? ""} value={v.batch_id ?? ""} onChange={s("batch_id")} /></Field>
      )}
      <Field label="Note"><Input value={v.note ?? ""} onChange={s("note")} /></Field>
    </ActionForm>
  );
}

function AdjustmentForm({ lookups, onDone }: { lookups: Lookups; onDone: (r: OperationResult) => void }) {
  const [v, setV] = useState<Record<string, string>>(ownLocation(lookups));
  const s = (k: string) => (e: { target: { value: string } } | string) => setV((o) => ({ ...o, [k]: typeof e === "string" ? e : e.target.value }));
  const batched = usesBatches(lookups.resources, v.resource_id ?? "");
  return (
    <ActionForm
      submitLabel="Save adjustment"
      onSubmit={() => api.post<OperationResult>("/inventory/adjustments", {
        resource_id: num(v.resource_id ?? ""), location_id: num(v.location_id ?? ""), batch_id: num(v.batch_id ?? ""),
        quantity_change: num(v.quantity_change ?? ""), note: v.note ?? "",
      }).then(onDone)}
    >
      <Field label="Resource"><Select required value={v.resource_id} onChange={s("resource_id")} options={lookups.resourceOptions} placeholder="Choose…" /></Field>
      <LocationField value={v.location_id} onChange={s("location_id")} lookups={lookups} />
      {batched && <Field label="Batch"><BatchSelect resourceId={v.resource_id ?? ""} locationId={v.location_id ?? ""} value={v.batch_id ?? ""} onChange={s("batch_id")} /></Field>}
      <Field label="Change" hint="Negative removes stock (e.g. -5), positive adds it."><Input required type="number" value={v.quantity_change ?? ""} onChange={s("quantity_change")} /></Field>
      <Field label="Reason"><Input required minLength={3} value={v.note ?? ""} onChange={s("note")} /></Field>
    </ActionForm>
  );
}

/** Location filter: admins only (a local user has exactly one location). */
function LocationFilter({ value, onChange, options }: {
  value: string | undefined; onChange: (v: string) => void; options: { value: number; label: string }[];
}) {
  const { isAdmin } = useAuth();
  if (!isAdmin) return null;
  return <Select value={value} onChange={onChange} options={options} placeholder="All locations" />;
}

/** Location in a form: a choice for admins, a fixed label for a local user (their own location, preselected). */
function LocationField({ value, onChange, lookups }: { value: string | undefined; onChange: (v: string) => void; lookups: Lookups }) {
  const { isAdmin, user } = useAuth();
  const own = !isAdmin && user?.location_id ? String(user.location_id) : null;
  useEffect(() => { if (own && value !== own) onChange(own); }, [own, value, onChange]);
  if (!isAdmin) {
    return <Field label="Location"><div className="rounded-lg bg-slate-50 px-3 py-2 text-sm text-slate-700">{user?.location_name}</div></Field>;
  }
  return <Field label="Location"><Select required value={value} onChange={onChange} options={lookups.locationOptions} placeholder="Choose…" /></Field>;
}
