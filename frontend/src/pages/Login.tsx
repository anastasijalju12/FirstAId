import { useState, type FormEvent } from "react";
import { useAuth } from "../api/auth";
import { Button, ErrorBox, Field, Input } from "../components/ui";

export default function LoginPage() {
  const { login } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    login(email, password).catch((err: Error) => setError(err.message)).finally(() => setBusy(false));
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-slate-50 p-4">
      <form onSubmit={submit} className="w-full max-w-sm space-y-4 rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
        <div>
          <div className="text-xl font-bold text-slate-900">FirstAId</div>
          <div className="text-sm text-slate-500">Medical resource planning · sign in</div>
        </div>
        <Field label="Email">
          <Input type="email" required autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} />
        </Field>
        <Field label="Password">
          <Input type="password" required autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
        </Field>
        <ErrorBox error={error} />
        <Button type="submit" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</Button>
        <p className="text-xs text-slate-500">Accounts are created by an administrator.</p>
      </form>
    </div>
  );
}
