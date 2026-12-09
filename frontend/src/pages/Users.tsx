import { useState } from "react";
import { useAuth } from "../api/auth";
import { api } from "../api/client";
import { useLookups } from "../api/lookups";
import type { Role, User } from "../api/types";
import {
  ActionForm, Badge, Button, Card, ErrorBox, Field, Input, Loading, Modal, Select, Table, Td, fmtDateTime, useLoad,
} from "../components/ui";

const ROLE_OPTIONS = [{ value: "ADMIN", label: "Administrator" }, { value: "LOCAL_USER", label: "Local user (one location)" }];

export default function UsersPage() {
  const { user: me } = useAuth();
  const lookups = useLookups();
  const { data, error, loading, reload } = useLoad(() => api.get<User[]>("/users"), []);
  const [dialog, setDialog] = useState<{ kind: "new" } | { kind: "edit" | "password"; u: User } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const done = (msg: string) => { setDialog(null); setNotice(msg); reload(); };
  const setActive = (u: User, is_active: boolean) => {
    setActionError(null);
    api.patch(`/users/${u.id}`, { version: u.version, is_active })
      .then(() => done(`${u.full_name} ${is_active ? "activated" : "deactivated"}.`))
      .catch((e: Error) => { setActionError(e.message); reload(); });
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h1 className="text-xl font-semibold text-slate-900">Users</h1>
        <Button onClick={() => setDialog({ kind: "new" })}>New user</Button>
      </div>
      <p className="text-sm text-slate-600">
        Administrators see and manage everything. A local user works with one location only: its stock, consumption,
        adjustments, deliveries to it, its alerts and order requests. Deactivating a user or changing their access signs them out.
      </p>
      <Card>
        {notice && <div className="mb-3 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-800">{notice}</div>}
        <ErrorBox error={actionError ?? error} />
        <Loading loading={loading && !data} />
        {data && (
          <Table head={["Name", "Email", "Role", "Location", "Last sign-in", "Status", ""]} empty={data.length === 0}>
            {data.map((u) => (
              <tr key={u.id} className={u.is_active ? "" : "opacity-60"}>
                <Td className="font-medium">{u.full_name}{u.id === me?.id && <span className="text-xs text-slate-500"> (you)</span>}</Td>
                <Td className="text-slate-600">{u.email}</Td>
                <Td>{u.role === "ADMIN" ? <Badge color="violet">Admin</Badge> : <Badge color="blue">Local user</Badge>}</Td>
                <Td>{u.location_name ?? "—"}</Td>
                <Td className="whitespace-nowrap text-xs text-slate-500">{fmtDateTime(u.last_login_at)}</Td>
                <Td>{u.is_active ? <Badge color="green">Active</Badge> : <Badge>Inactive</Badge>}</Td>
                <Td className="whitespace-nowrap text-right">
                  <Button small variant="ghost" onClick={() => setDialog({ kind: "edit", u })}>Edit</Button>
                  <Button small variant="ghost" onClick={() => setDialog({ kind: "password", u })}>Reset password</Button>
                  {u.id !== me?.id && (u.is_active
                    ? <Button small variant="danger" onClick={() => setActive(u, false)}>Deactivate</Button>
                    : <Button small variant="secondary" onClick={() => setActive(u, true)}>Activate</Button>)}
                </Td>
              </tr>
            ))}
          </Table>
        )}
      </Card>
      {dialog?.kind === "new" && (
        <Modal title="New user" onClose={() => setDialog(null)}>
          <UserForm lookups={lookups} onCancel={() => setDialog(null)} onDone={(u) => done(`User ${u.email} created.`)} />
        </Modal>
      )}
      {dialog?.kind === "edit" && (
        <Modal title={`Edit ${dialog.u.full_name}`} onClose={() => setDialog(null)}>
          <UserForm lookups={lookups} user={dialog.u} onCancel={() => setDialog(null)} onDone={(u) => done(`User ${u.email} saved.`)} />
        </Modal>
      )}
      {dialog?.kind === "password" && (
        <Modal title={`Reset password: ${dialog.u.full_name}`} onClose={() => setDialog(null)}>
          <PasswordForm u={dialog.u} onCancel={() => setDialog(null)} onDone={() => done(`Password of ${dialog.u.email} changed; their sessions were signed out.`)} />
        </Modal>
      )}
    </div>
  );
}

type Lookups = ReturnType<typeof useLookups>;

function UserForm({ lookups, user, onCancel, onDone }: {
  lookups: Lookups; user?: User; onCancel: () => void; onDone: (u: User) => void;
}) {
  const [v, setV] = useState<Record<string, string>>({
    email: user?.email ?? "", full_name: user?.full_name ?? "", role: user?.role ?? "LOCAL_USER",
    location_id: user?.location_id ? String(user.location_id) : "", password: "",
  });
  const s = (k: string) => (e: { target: { value: string } } | string) => setV((o) => ({ ...o, [k]: typeof e === "string" ? e : e.target.value }));
  const local = (v.role as Role) === "LOCAL_USER";
  const location_id = local && v.location_id ? Number(v.location_id) : null;
  return (
    <ActionForm
      submitLabel={user ? "Save" : "Create user"}
      onCancel={onCancel}
      onSubmit={() => (user
        ? api.patch<User>(`/users/${user.id}`, { version: user.version, full_name: v.full_name, role: v.role, location_id })
        : api.post<User>("/users", { email: v.email, full_name: v.full_name, role: v.role, location_id, password: v.password })
      ).then(onDone)}
    >
      {!user && <Field label="Email"><Input required type="email" value={v.email} onChange={s("email")} /></Field>}
      <Field label="Full name"><Input required value={v.full_name} onChange={s("full_name")} /></Field>
      <Field label="Role"><Select required value={v.role} onChange={s("role")} options={ROLE_OPTIONS} /></Field>
      {local && <Field label="Location"><Select required value={v.location_id} onChange={s("location_id")} options={lookups.locationOptions} placeholder="Choose…" /></Field>}
      {!user && <Field label="Initial password" hint="At least 10 characters. Give it to the user privately."><Input required type="password" minLength={10} autoComplete="new-password" value={v.password} onChange={s("password")} /></Field>}
    </ActionForm>
  );
}

function PasswordForm({ u, onCancel, onDone }: { u: User; onCancel: () => void; onDone: () => void }) {
  const [password, setPassword] = useState("");
  return (
    <ActionForm submitLabel="Set password" onCancel={onCancel}
      onSubmit={() => api.post(`/users/${u.id}/password`, { password }).then(onDone)}>
      <Field label="New password" hint="At least 10 characters."><Input required type="password" minLength={10} autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} /></Field>
    </ActionForm>
  );
}
