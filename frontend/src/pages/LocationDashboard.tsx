import { Link } from "react-router-dom";
import { attentionChanged } from "../api/attention";
import { api } from "../api/client";
import type { AlertStatus, LocationDashboard } from "../api/types";
import {
  Button, Card, ErrorBox, Loading, SeverityBadge, Stat, StatusBadge, Table, Td, fmtDate, fmtDateTime, fmtNum, label, useLoad,
} from "../components/ui";
import { AttentionPanel } from "../components/AttentionPanel";
import { alertLink } from "./Alerts";
import { RequestOrderFromAlert } from "./Requests";

/** Dashboard of a local user: their own location only (no prices, forecasts or recommendations). */
export default function LocationDashboardPage() {
  const { data, error, loading, reload } = useLoad(() => api.get<LocationDashboard>("/dashboard/location"), []);
  const setStatus = (id: number, version: number, status: AlertStatus) =>
    api.patch(`/alerts/${id}`, { status, version }).then(() => { attentionChanged(); reload(); });

  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold text-slate-900">{data ? data.location_name : "Dashboard"}</h1>
      <ErrorBox error={error} />
      <Loading loading={loading && !data} />
      {data && (
        <>
          <AttentionPanel
            tone={data.attention.urgent_open_alerts > 0 ? "critical" : data.alerts.length > 0 ? "warn" : "calm"}
            summary={data.alerts.length === 0 ? "nothing open" : <>
              {data.attention.open_alerts} open alert{data.attention.open_alerts === 1 ? "" : "s"}
              {data.attention.urgent_open_alerts > 0 && <> (<span className="font-medium text-red-700">{data.attention.urgent_open_alerts} critical/high</span>)</>}
              {data.attention.acknowledged_alerts > 0 && ` · ${data.attention.acknowledged_alerts} acknowledged`}
            </>}
            links={<Link className="text-sm text-blue-700 hover:underline" to="/alerts">All alerts →</Link>}
          >
            <Table head={["Severity", "Alert", "Resource", "Status", ""]} empty={data.alerts.length === 0}>
              {data.alerts.map((a) => (
                <tr key={a.id}>
                  <Td><SeverityBadge severity={a.severity} /></Td>
                  <Td><Link to={alertLink(a.id)} className="font-medium text-slate-800 hover:underline">{a.title}</Link>
                    <div className="text-xs text-slate-500">{label(a.alert_type)}</div></Td>
                  <Td>{a.resource_name ?? "—"}</Td>
                  <Td><StatusBadge status={a.status} /></Td>
                  <Td className="whitespace-nowrap">
                    <div className="flex flex-col items-start gap-1">
                      <RequestOrderFromAlert alert={a} onDone={reload} />
                      {a.status === "OPEN" && <Button small variant="secondary" onClick={() => void setStatus(a.id, a.version, "ACKNOWLEDGED")}>Acknowledge</Button>}
                      {a.status === "ACKNOWLEDGED" && <Button small variant="ghost" onClick={() => void setStatus(a.id, a.version, "OPEN")}>Unacknowledge</Button>}
                    </div>
                  </Td>
                </tr>
              ))}
            </Table>
          </AttentionPanel>

          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <Stat label="Open alerts" value={data.attention.open_alerts} tone={data.attention.urgent_open_alerts > 0 ? "bad" : data.attention.open_alerts > 0 ? "warn" : "default"}
              hint={`${data.attention.urgent_open_alerts} critical or high`} />
            <Stat label="Resources in stock" value={fmtNum(data.resources_in_stock)} />
            <Stat label="Units in stock" value={fmtNum(data.total_stock_quantity)} />
            <Stat label="Deliveries on the way" value={data.open_deliveries.length} />
          </div>

          <div className="grid gap-4 lg:grid-cols-2">
            <Card title="Expected deliveries" actions={<Link className="text-sm text-blue-700 hover:underline" to="/deliveries">Receive →</Link>}>
              <Table head={["Resource", "Quantity", "Expected", "Status"]} empty={data.open_deliveries.length === 0}>
                {data.open_deliveries.map((d) => (
                  <tr key={d.id}>
                    <Td>{d.resource_name}</Td>
                    <Td>{fmtNum(d.quantity)} {d.unit}</Td>
                    <Td>{fmtDate(d.expected_date)}</Td>
                    <Td><StatusBadge status={d.status} /></Td>
                  </tr>
                ))}
              </Table>
            </Card>
            <Card title="Expiring soon" actions={<Link className="text-sm text-blue-700 hover:underline" to="/inventory">Inventory →</Link>}>
              <Table head={["Resource", "Batch", "Expires", "Quantity"]} empty={data.expiring_soon.length === 0}>
                {data.expiring_soon.map((e) => (
                  <tr key={`${e.batch_id}-${e.location_id}`}>
                    <Td>{e.resource_name}</Td>
                    <Td>{e.batch_number}</Td>
                    <Td>{fmtDate(e.expiry_date)}</Td>
                    <Td>{fmtNum(e.quantity)}</Td>
                  </tr>
                ))}
              </Table>
            </Card>
          </div>

          <Card title="Recent stock changes">
            <Table head={["When", "Type", "Resource", "Quantity", "By"]} empty={data.recent_movements.length === 0}>
              {data.recent_movements.map((m) => (
                <tr key={m.id}>
                  <Td className="whitespace-nowrap text-xs text-slate-500">{fmtDateTime(m.created_at)}</Td>
                  <Td>{label(m.movement_type)}</Td>
                  <Td>{m.resource_name}{m.batch_number ? <span className="text-xs text-slate-500"> · {m.batch_number}</span> : null}</Td>
                  <Td>{m.quantity > 0 ? "+" : ""}{fmtNum(m.quantity)}</Td>
                  <Td className="text-xs text-slate-500">{m.created_by_name ?? "—"}</Td>
                </tr>
              ))}
            </Table>
          </Card>
        </>
      )}
    </div>
  );
}
