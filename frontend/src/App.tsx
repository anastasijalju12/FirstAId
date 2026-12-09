import { useEffect, useState } from "react";

export default function App() {
  const [health, setHealth] = useState<string>("checking…");
  useEffect(() => {
    fetch("/api/v1/dashboard/summary")
      .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
      .then((d) => setHealth(`${d.active_resources} active resources`))
      .catch((e) => setHealth(`backend not reachable (${e})`));
  }, []);
  return (
    <main className="p-8">
      <h1 className="text-2xl font-semibold text-slate-800">FirstAId</h1>
      <p className="text-slate-600">{health}</p>
    </main>
  );
}
