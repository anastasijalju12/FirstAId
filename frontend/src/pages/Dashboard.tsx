import { Link } from "react-router-dom";
import { api } from "../api/client";
import { useLookups } from "../api/lookups";
import type { DashboardSummary } from "../api/types";
import {
  Badge, Card, Empty, ErrorBox, Loading, SeverityBadge, SimulatedBadge, Stat, StatusBadge, Table, Td,
  fmtDate, fmtDateTime, fmtNum, label, useLoad,
} from "../components/ui";

export default function Dashboard() {
  const { data, error, loading } = useLoad(() => api.get<DashboardSummary>("/dashboard/summary"), []);
  const { resources, locations } = useLookups();
  if (!data) return <div className="space-y-3"><h1 className="text-xl font-semibold">Dashboard</h1><Loading loading={loading} /><ErrorBox error={error} /></div>;

  const sev = data.open_alerts_by_severity;
  const urgent = (sev.CRITICAL ?? 0) + (sev.HIGH ?? 0);
  return (
    <div className="space-y-5">
      <h1 className="text-xl font-semibold text-slate-900">Dashboard</h1>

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

        <Card title="Suggestions to review" actions={<Link className="text-sm text-blue-700" to="/alerts">Review →</Link>}>
          {data.pending_recommendations.length === 0 ? <Empty>No open suggestions.</Empty> : (
            <Table head={["Type", "Resource", "Qty", "For", "Order by", ""]}>
              {data.pending_recommendations.map((r) => (
                <tr key={r.id}>
                  <Td><Badge color={r.recommendation_type === "PURCHASE" ? "blue" : "amber"}>{label(r.recommendation_type)}</Badge></Td>
                  <Td className="font-medium">{r.resource_name}</Td>
                  <Td>{fmtNum(r.suggested_quantity)} {r.unit}</Td>
                  <Td>{r.destination_location_name}{r.source_location_name ? ` ← ${r.source_location_name}` : r.supplier_name ? ` ← ${r.supplier_name}` : ""}</Td>
                  <Td>{fmtDate(r.order_by)}</Td>
                  <Td><StatusBadge status={r.status} /> <SimulatedBadge show={r.is_simulated} /></Td>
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

        <Card title="Open alerts">
          {data.recent_alerts.length === 0 ? <Empty>No open alerts.</Empty> : (
            <ul className="space-y-2">
              {data.recent_alerts.map((a) => (
                <li key={a.id} className="flex items-start gap-2 text-sm">
                  <SeverityBadge severity={a.severity} />
                  <span className="flex-1">{a.title}</span>
                  <SimulatedBadge show={a.is_simulated} />
                </li>
              ))}
            </ul>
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
        Open purchase orders: {data.open_purchase_orders} · Open deliveries: {data.open_deliveries}. Values marked
        SIMULATED come from the mock ML component and are not real predictions.
      </p>
    </div>
  );
}
