import { useAuth } from "../api/auth";
import { useState } from "react";
import { api } from "../api/client";
import type { Category, Resource } from "../api/types";
import {
  ActionForm, Badge, Button, Card, ErrorBox, Field, Input, Modal, Select, Table, Td, label, useLoad,
} from "../components/ui";

const EQUIPMENT_STATUS = ["OPERATIONAL", "MAINTENANCE", "OUT_OF_SERVICE", "RETIRED"];

export default function ResourcesPage() {
  const { isAdmin } = useAuth();
  const [category, setCategory] = useState("");
  const [name, setName] = useState("");
  const [active, setActive] = useState("true");
  const [editing, setEditing] = useState<Resource | "new" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const { data, error: loadError, reload } = useLoad(
    () => api.get<Resource[]>("/resources", { category, name, is_active: active, limit: 500 }),
    [category, name, active],
  );

  const deactivate = (r: Resource) => {
    if (!confirm(`Deactivate ${r.name}? Stock and history are kept; it can no longer be received or ordered.`)) return;
    api.del(`/resources/${r.id}`).then(reload).catch((e: Error) => setError(e.message));
  };
  const activate = (r: Resource) => {
    api.post(`/resources/${r.id}/activate`).then(reload).catch((e: Error) => setError(e.message));
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h1 className="text-xl font-semibold text-slate-900">{isAdmin ? "Resources" : "Catalog"}</h1>
        {isAdmin && <Button onClick={() => setEditing("new")}>New resource</Button>}
      </div>
      <Card>
        <div className="mb-3 grid gap-2 sm:grid-cols-3">
          <Input placeholder="Search name or code…" value={name} onChange={(e) => setName(e.target.value)} />
          <Select value={category} onChange={setCategory} placeholder="All categories"
            options={[{ value: "MEDICINE", label: "Medicines" }, { value: "MEDICAL_EQUIPMENT", label: "Medical equipment" }]} />
          <Select value={active} onChange={setActive} placeholder="Active and inactive"
            options={[{ value: "true", label: "Active only" }, { value: "false", label: "Inactive only" }]} />
        </div>
        <ErrorBox error={error ?? loadError} />
        {data && (
          <Table head={["Name", "Code", "Category", "Unit", "Details", "Status", ""]} empty={data.length === 0}>
            {data.map((r) => (
              <tr key={r.id}>
                <Td className="font-medium">{r.name}</Td>
                <Td className="text-slate-600">{r.code}</Td>
                <Td>{label(r.category)}</Td>
                <Td>{r.unit}</Td>
                <Td className="text-xs text-slate-600">
                  {r.medicine && <>{r.medicine.active_ingredient} {r.medicine.strength}, {r.medicine.pharmaceutical_form}{r.medicine.atc_code && <> · ATC {r.medicine.atc_code}</>}</>}
                  {r.medical_equipment && <>{r.medical_equipment.manufacturer} {r.medical_equipment.model}{r.medical_equipment.capacity && <> · {r.medical_equipment.capacity}</>} · {label(r.medical_equipment.equipment_status)}</>}
                </Td>
                <Td>{r.is_active ? <Badge color="green">Active</Badge> : <Badge>Inactive</Badge>}</Td>
                <Td className="whitespace-nowrap text-right">
                  {isAdmin && <>
                  <Button small variant="ghost" onClick={() => setEditing(r)}>Edit</Button>
                  {r.is_active
                    ? <Button small variant="danger" onClick={() => deactivate(r)}>Deactivate</Button>
                    : <Button small variant="secondary" onClick={() => activate(r)}>Activate</Button>}
                  </>}
                </Td>
              </tr>
            ))}
          </Table>
        )}
      </Card>
      {editing && (
        <Modal title={editing === "new" ? "New resource" : `Edit ${editing.name}`} onClose={() => setEditing(null)}>
          <ResourceForm resource={editing === "new" ? null : editing} onDone={() => { setEditing(null); reload(); }} />
        </Modal>
      )}
    </div>
  );
}

function ResourceForm({ resource, onDone }: { resource: Resource | null; onDone: () => void }) {
  const [v, setV] = useState<Record<string, string>>(() => ({
    name: resource?.name ?? "",
    code: resource?.code ?? "",
    category: resource?.category ?? "MEDICINE",
    unit: resource?.unit ?? "",
    description: resource?.description ?? "",
    is_active: String(resource?.is_active ?? true),
    active_ingredient: resource?.medicine?.active_ingredient ?? "",
    strength: resource?.medicine?.strength ?? "",
    pharmaceutical_form: resource?.medicine?.pharmaceutical_form ?? "",
    atc_code: resource?.medicine?.atc_code ?? "",
    manufacturer: resource?.medical_equipment?.manufacturer ?? "",
    model: resource?.medical_equipment?.model ?? "",
    serial_number: resource?.medical_equipment?.serial_number ?? "",
    capacity: resource?.medical_equipment?.capacity ?? "",
    equipment_status: resource?.medical_equipment?.equipment_status ?? "OPERATIONAL",
  }));
  const s = (k: string) => (e: { target: { value: string } } | string) => setV((o) => ({ ...o, [k]: typeof e === "string" ? e : e.target.value }));
  const category = v.category as Category;
  const opt = (x: string) => (x.trim() === "" ? null : x.trim());

  const submit = () => {
    const details =
      category === "MEDICINE"
        ? { medicine: { active_ingredient: v.active_ingredient, strength: v.strength, pharmaceutical_form: v.pharmaceutical_form, atc_code: opt(v.atc_code.toUpperCase()) } }
        : { medical_equipment: { manufacturer: v.manufacturer, model: v.model, serial_number: opt(v.serial_number), capacity: opt(v.capacity), equipment_status: v.equipment_status } };
    const common = { name: v.name, code: v.code, unit: v.unit, description: opt(v.description), is_active: v.is_active === "true", ...details };
    return (resource
      ? api.put(`/resources/${resource.id}`, { ...common, version: resource.version })
      : api.post("/resources", { ...common, category })
    ).then(onDone);
  };

  return (
    <ActionForm onSubmit={submit} submitLabel={resource ? "Save changes" : "Create resource"}>
      <Field label="Category">
        {resource ? <div className="text-sm">{label(category)} <span className="text-xs text-slate-500">(cannot be changed)</span></div> : (
          <Select value={v.category} onChange={s("category")} options={[{ value: "MEDICINE", label: "Medicine" }, { value: "MEDICAL_EQUIPMENT", label: "Medical equipment" }]} />
        )}
      </Field>
      <div className="grid grid-cols-2 gap-3">
        <Field label="Name"><Input required value={v.name} onChange={s("name")} /></Field>
        <Field label="Code"><Input required value={v.code} onChange={s("code")} /></Field>
      </div>
      <div className="grid grid-cols-2 gap-3">
        <Field label="Unit" hint="e.g. packages, vials, pieces"><Input required value={v.unit} onChange={s("unit")} /></Field>
        <Field label="Status"><Select value={v.is_active} onChange={s("is_active")} options={[{ value: "true", label: "Active" }, { value: "false", label: "Inactive" }]} /></Field>
      </div>
      <Field label="Description"><Input value={v.description} onChange={s("description")} /></Field>

      {category === "MEDICINE" ? (
        <fieldset className="space-y-3 rounded-lg border border-slate-200 p-3">
          <legend className="px-1 text-xs font-semibold uppercase text-slate-500">Medicine</legend>
          <Field label="Active ingredient"><Input required value={v.active_ingredient} onChange={s("active_ingredient")} /></Field>
          <div className="grid grid-cols-3 gap-3">
            <Field label="Strength"><Input required value={v.strength} onChange={s("strength")} /></Field>
            <Field label="Form"><Input required value={v.pharmaceutical_form} onChange={s("pharmaceutical_form")} /></Field>
            <Field label="ATC code"><Input value={v.atc_code} onChange={s("atc_code")} placeholder="N02BE01" /></Field>
          </div>
          <p className="text-xs text-slate-500">Medicines are stocked per batch with an expiry date.</p>
        </fieldset>
      ) : (
        <fieldset className="space-y-3 rounded-lg border border-slate-200 p-3">
          <legend className="px-1 text-xs font-semibold uppercase text-slate-500">Medical equipment</legend>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Manufacturer"><Input required value={v.manufacturer} onChange={s("manufacturer")} /></Field>
            <Field label="Model"><Input required value={v.model} onChange={s("model")} /></Field>
          </div>
          <div className="grid grid-cols-3 gap-3">
            <Field label="Serial number"><Input value={v.serial_number} onChange={s("serial_number")} /></Field>
            <Field label="Capacity"><Input value={v.capacity} onChange={s("capacity")} /></Field>
            <Field label="Status"><Select value={v.equipment_status} onChange={s("equipment_status")} options={EQUIPMENT_STATUS.map((x) => ({ value: x, label: label(x) }))} /></Field>
          </div>
          <p className="text-xs text-slate-500">Equipment is stocked by quantity, without batches.</p>
        </fieldset>
      )}
    </ActionForm>
  );
}
