import { useMemo, useState } from "react";
import { api } from "../api/client";
import type { Criticality, EffectivePolicy, LeadTimeEstimate, LeadTimeSource, PlanningPolicy } from "../api/types";
import {
  ActionForm, Badge, Button, Card, ErrorBox, Field, Input, Loading, Modal, Select, Table, Td, label, useLoad,
} from "../components/ui";

const CRITICALITY: Criticality[] = ["LOW", "MEDIUM", "HIGH", "CRITICAL"];
const LT_SOURCES: { value: LeadTimeSource; label: string }[] = [
  { value: "INSTITUTION", label: "Set by the institution" },
  { value: "HISTORICAL_ESTIMATE", label: "Estimate from past deliveries" },
  { value: "SUPPLIER_OFFER_ESTIMATE", label: "Temporary: shortest supplier offer" },
];

type Scope = { resourceId: number; resourceName: string; locationId: number | null; locationName: string | null };

/** One value of the effective policy: where it comes from is shown, unknown stays visibly unknown. */
function Val({ v, suffix = "" }: { v: { value: number | string | null; source: string | null }; suffix?: string }) {
  if (v.value === null) return <span className="text-amber-700">not set</span>;
  return (
    <span>
      {typeof v.value === "string" ? label(v.value) : v.value}{suffix}
      {v.source === "RESOURCE" && <span className="ml-1 text-xs text-slate-400" title="Inherited from the resource default">(default)</span>}
    </span>
  );
}

export default function PlanningPage() {
  const overview = useLoad(() => api.get<EffectivePolicy[]>("/planning-policies/overview"), []);
  const policies = useLoad(() => api.get<PlanningPolicy[]>("/planning-policies"), []);
  const [editing, setEditing] = useState<Scope | null>(null);
  const [onlyMissing, setOnlyMissing] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const reload = () => { overview.reload(); policies.reload(); };

  const rows = (overview.data ?? []).filter((r) => r.supported && (!onlyMissing || !r.complete));
  const equipment = (overview.data ?? []).filter((r) => !r.supported);
  const complete = (overview.data ?? []).filter((r) => r.complete).length;
  const planned = (overview.data ?? []).filter((r) => r.supported).length;
  const resources = useMemo(() => {
    const m = new Map<number, string>();
    (overview.data ?? []).filter((r) => r.supported).forEach((r) => m.set(r.resource_id, r.resource_name));
    return [...m.entries()];
  }, [overview.data]);
  const byResource = (id: number) => (policies.data ?? []).find((p) => p.resource_id === id && p.location_id === null);

  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold text-slate-900">Planning policies</h1>
      <Card>
        <p className="text-sm text-slate-600">
          The planner needs, for each medicine and location: criticality, minimum required stock, how many days an
          order should cover, and a planning lead time. Set a default per resource and override it for a location
          where it differs. Nothing is filled in automatically: with a missing value the ML planner (contract 2.0) gives
          a forecast but no order recommendation; the simulated planner used until then falls back to a default rule
          and says so in the recommendation. Saving or removing a policy recalculates the affected recommendations.
          Criticality levels map to illustrative service-level targets (90 / 95 / 99 / 99.9 %), not medical standards.
        </p>
        <p className="mt-2 text-sm text-slate-700">
          <strong>{complete}</strong> of <strong>{planned}</strong> planned resource/location pairs have a complete policy.
        </p>
      </Card>

      {notice && <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-800">{notice}</div>}

      <Card title="Resource defaults">
        <Loading loading={policies.loading} />
        <ErrorBox error={policies.error} />
        <Table head={["", "Resource", "Criticality", "Minimum stock", "Coverage", "Lead time", "Source"]} empty={!resources.length}>
          {resources.map(([id, name]) => {
            const p = byResource(id);
            return (
              <tr key={id}>
                <Td><Button small variant="secondary" onClick={() => setEditing({ resourceId: id, resourceName: name, locationId: null, locationName: null })}>Edit</Button></Td>
                <Td className="font-medium">{name}{p?.is_synthetic && <span className="ml-2"><Badge color="violet" title="Generated with the demo data">synthetic</Badge></span>}</Td>
                <Td>{p?.criticality ? label(p.criticality) : "—"}</Td>
                <Td>{p?.minimum_required_stock ?? "—"}</Td>
                <Td>{p?.coverage_days != null ? `${p.coverage_days} days` : "—"}</Td>
                <Td>{p?.lead_time_days != null ? `${p.lead_time_days} days` : "—"}</Td>
                <Td className="text-xs text-slate-500">{p?.lead_time_source ? label(p.lead_time_source) : ""}</Td>
              </tr>
            );
          })}
        </Table>
      </Card>

      <Card
        title="Effective policy per location"
        actions={<label className="flex items-center gap-2 text-sm text-slate-600"><input type="checkbox" checked={onlyMissing} onChange={(e) => setOnlyMissing(e.target.checked)} /> Only incomplete</label>}
      >
        <Loading loading={overview.loading} />
        <ErrorBox error={overview.error} />
        <Table head={["", "Resource", "Location", "Criticality", "Minimum stock", "Coverage", "Lead time", "Status"]} empty={!rows.length}>
          {rows.map((r) => (
            <tr key={`${r.resource_id}-${r.location_id}`}>
              <Td>
                <Button small variant="secondary" onClick={() => setEditing({ resourceId: r.resource_id, resourceName: r.resource_name, locationId: r.location_id, locationName: r.location_name })}>
                  {r.location_policy_id ? "Edit override" : "Override"}
                </Button>
              </Td>
              <Td className="font-medium">{r.resource_name}</Td>
              <Td>{r.location_name}</Td>
              <Td><Val v={r.criticality} /></Td>
              <Td><Val v={r.minimum_required_stock} /></Td>
              <Td><Val v={r.coverage_days} suffix=" days" /></Td>
              <Td><Val v={r.lead_time_days} suffix=" days" /></Td>
              <Td>
                {r.complete ? <Badge color="green">Complete</Badge> : <Badge color="amber" title={`Missing: ${r.missing.join(", ")}`}>Forecast only</Badge>}
                {r.warnings.map((w) => <div key={w} className="mt-1 text-xs text-slate-500">{w}</div>)}
              </Td>
            </tr>
          ))}
        </Table>
        {equipment.length > 0 && (
          <p className="mt-3 text-xs text-slate-500">
            Not planned by the ML component (reusable equipment needs capacity planning, not consumption forecasts):{" "}
            {[...new Set(equipment.map((e) => e.resource_name))].join(", ")}.
          </p>
        )}
      </Card>

      {editing && (
        <PolicyForm
          scope={editing}
          existing={(policies.data ?? []).find((p) => p.resource_id === editing.resourceId && p.location_id === editing.locationId)}
          onClose={() => setEditing(null)}
          onSaved={(what) => {
            const where = editing.locationName ? ` at ${editing.locationName}` : " at every location";
            setNotice(`Policy ${what}. Recommendations for ${editing.resourceName}${where} are being recalculated with it; `
              + "the new ones appear under Alerts & Recommendations in a few seconds and replace the undecided older ones.");
            setEditing(null);
            reload();
          }}
        />
      )}
    </div>
  );
}

function PolicyForm({ scope, existing, onClose, onSaved }: {
  scope: Scope; existing?: PlanningPolicy; onClose: () => void; onSaved: (what: "saved" | "removed") => void;
}) {
  const s = (n: number | null | undefined) => (n === null || n === undefined ? "" : String(n));
  const [criticality, setCriticality] = useState(existing?.criticality ?? "");
  const [minStock, setMinStock] = useState(s(existing?.minimum_required_stock));
  const [coverage, setCoverage] = useState(s(existing?.coverage_days));
  const [leadTime, setLeadTime] = useState(s(existing?.lead_time_days));
  const [ltSource, setLtSource] = useState<string>(existing?.lead_time_source ?? "");
  const [note, setNote] = useState(existing?.note ?? "");
  const [estimate, setEstimate] = useState<LeadTimeEstimate | null>(null);
  const [estimateError, setEstimateError] = useState<string | null>(null);
  const isOverride = scope.locationId !== null;
  const num = (v: string) => (v.trim() === "" ? null : Number(v));

  const useEstimate = () => {
    setEstimateError(null);
    api.get<LeadTimeEstimate>("/planning-policies/lead-time-estimate", { resource_id: scope.resourceId })
      .then((e) => {
        setEstimate(e);
        if (e.lead_time_days !== null) { setLeadTime(String(e.lead_time_days)); setLtSource("SUPPLIER_OFFER_ESTIMATE"); }
      })
      .catch((e: Error) => setEstimateError(e.message));
  };

  const title = isOverride ? `${scope.resourceName} at ${scope.locationName}` : `${scope.resourceName}: default for all locations`;
  return (
    <Modal title={title} onClose={onClose}>
      <ActionForm
        onCancel={onClose}
        onSubmit={() => api.put("/planning-policies", {
          resource_id: scope.resourceId,
          location_id: scope.locationId,
          criticality: criticality || null,
          minimum_required_stock: num(minStock),
          coverage_days: num(coverage),
          lead_time_days: num(leadTime),
          lead_time_source: leadTime.trim() ? ltSource || null : null,
          note: note.trim() || null,
          version: existing?.version,
        }).then(() => onSaved("saved"))}
      >
        {isOverride && <p className="text-xs text-slate-500">Leave a field empty to use the resource default.</p>}
        {existing?.is_synthetic && <p className="text-xs text-violet-700">These are synthetic demo values. Saving marks them as set by you.</p>}
        <div className="grid grid-cols-2 gap-3">
          <Field label="Criticality">
            <Select value={criticality} onChange={setCriticality} placeholder={isOverride ? "Use default" : "Not set"} options={CRITICALITY.map((c) => ({ value: c, label: label(c) }))} />
          </Field>
          <Field label="Minimum required stock" hint="Institution's safety floor, in the resource unit">
            <Input type="number" min={0} value={minStock} onChange={(e) => setMinStock(e.target.value)} />
          </Field>
          <Field label="Coverage (days)" hint="Days an order should cover after it arrives (1–30)">
            <Input type="number" min={1} max={30} value={coverage} onChange={(e) => setCoverage(e.target.value)} />
          </Field>
          <Field label="Planning lead time (days)" hint="Order to arrival, 1–30, independent of a supplier">
            <Input type="number" min={1} max={30} value={leadTime} onChange={(e) => setLeadTime(e.target.value)} />
          </Field>
        </div>
        {leadTime.trim() !== "" && (
          <Field label="Lead time comes from">
            <Select value={ltSource} onChange={setLtSource} required options={LT_SOURCES} placeholder="Choose…" />
          </Field>
        )}
        <div className="text-xs text-slate-500">
          <Button small variant="secondary" onClick={useEstimate}>Use shortest supplier offer (temporary)</Button>
          {estimate && <p className="mt-1">{estimate.note}</p>}
          <ErrorBox error={estimateError} />
        </div>
        <Field label="Note"><Input value={note} onChange={(e) => setNote(e.target.value)} maxLength={1000} /></Field>
        {existing && (
          <div className="text-right">
            <Button small variant="danger" onClick={() => { api.del(`/planning-policies/${existing.id}`).then(() => onSaved("removed")); }}>
              {isOverride ? "Remove override" : "Clear default"}
            </Button>
          </div>
        )}
      </ActionForm>
    </Modal>
  );
}
