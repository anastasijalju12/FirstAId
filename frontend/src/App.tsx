import type { ReactNode } from "react";
import { BrowserRouter, NavLink, Route, Routes } from "react-router-dom";
import { useAttention } from "./api/attention";
import { AuthProvider, useAuth } from "./api/auth";
import { NotificationBell } from "./components/NotificationBell";
import AlertsPage from "./pages/Alerts";
import Dashboard from "./pages/Dashboard";
import ForecastsPage from "./pages/Forecasts";
import InventoryPage from "./pages/Inventory";
import LocationDashboardPage from "./pages/LocationDashboard";
import LoginPage from "./pages/Login";
import PlanningPage from "./pages/Planning";
import ProcurementPage, { DeliveriesPage } from "./pages/Procurement";
import RequestsPage from "./pages/Requests";
import ResourcesPage from "./pages/Resources";
import UsersPage from "./pages/Users";

type NavItem = { to: string; label: string; badge?: "alerts" | "requests" };

const ADMIN_NAV: NavItem[] = [
  { to: "/", label: "Dashboard" },
  { to: "/inventory", label: "Inventory" },
  { to: "/resources", label: "Resources" },
  { to: "/forecasts", label: "Forecasts" },
  { to: "/planning", label: "Planning policies" },
  { to: "/alerts", label: "Alerts & Recommendations", badge: "alerts" },
  { to: "/requests", label: "Order requests", badge: "requests" },
  { to: "/procurement", label: "Suppliers & Procurement" },
  { to: "/users", label: "Users" },
];
const LOCAL_NAV: NavItem[] = [
  { to: "/", label: "Dashboard" },
  { to: "/inventory", label: "Inventory" },
  { to: "/alerts", label: "Alerts", badge: "alerts" },
  { to: "/requests", label: "Order requests" },
  { to: "/deliveries", label: "Deliveries" },
  { to: "/resources", label: "Catalog" },
];

export default function App() {
  return (
    <AuthProvider>
      <BrowserRouter>
        <Gate />
      </BrowserRouter>
    </AuthProvider>
  );
}

function Gate() {
  const { user, checking } = useAuth();
  if (checking) return <div className="p-6 text-sm text-slate-500">Loading…</div>;
  if (!user) return <LoginPage />;
  return <Shell />;
}

function AdminOnly({ children }: { children: ReactNode }) {
  const { isAdmin } = useAuth();
  return isAdmin ? <>{children}</> : <div className="text-slate-600">This page is available to administrators only.</div>;
}

function Shell() {
  const { user, isAdmin, logout } = useAuth();
  const attention = useAttention();
  const nav = isAdmin ? ADMIN_NAV : LOCAL_NAV;
  return (
    <div className="flex min-h-screen">
      <aside className="sticky top-0 flex h-screen w-60 shrink-0 flex-col overflow-y-auto border-r border-slate-200 bg-white">
        <div className="flex items-start justify-between gap-2 px-5 py-5">
          <div>
            <div className="text-lg font-bold text-slate-900">FirstAId</div>
            <div className="text-xs text-slate-500">Medical resource planning</div>
          </div>
          <NotificationBell />
        </div>
        <nav className="flex flex-col gap-0.5 px-3">
          {nav.map((n) => (
            <NavLink
              key={n.to}
              to={n.to}
              end={n.to === "/"}
              className={({ isActive }) =>
                `rounded-lg px-3 py-2 text-sm font-medium ${
                  isActive ? "bg-blue-50 text-blue-700" : "text-slate-600 hover:bg-slate-50 hover:text-slate-900"
                }`
              }
            >
              <span className="flex items-center justify-between gap-2">
                {n.label}
                {n.badge === "requests" && attention && attention.submitted_requests > 0 && (
                  <span title={`${attention.submitted_requests} request(s) waiting for approval`}
                    className="min-w-5 rounded-full bg-amber-500 px-1.5 text-center text-xs font-semibold text-white">
                    {attention.submitted_requests}
                  </span>
                )}
                {n.badge === "alerts" && attention && attention.total > 0 && (
                  <span
                    title={isAdmin
                      ? `${attention.open_alerts} open alert(s), ${attention.pending_recommendations} recommendation(s) waiting for a decision`
                      : `${attention.open_alerts} open alert(s) at your location`}
                    className={`min-w-5 rounded-full px-1.5 text-center text-xs font-semibold text-white ${
                      attention.urgent_open_alerts > 0 ? "bg-red-600" : "bg-amber-500"
                    }`}
                  >
                    {attention.total}
                  </span>
                )}
              </span>
            </NavLink>
          ))}
        </nav>
        <div className="mt-auto border-t border-slate-100 px-5 py-4 text-sm">
          <div className="font-medium text-slate-800">{user!.full_name}</div>
          <div className="text-xs text-slate-500">
            {isAdmin ? "Administrator" : `Local user · ${user!.location_name}`}
          </div>
          <div className="truncate text-xs text-slate-400">{user!.email}</div>
          <button onClick={() => void logout()} className="mt-2 text-xs font-medium text-blue-700 hover:underline">Sign out</button>
        </div>
      </aside>
      <main className="min-w-0 flex-1 p-6">
        <Routes>
          <Route path="/" element={isAdmin ? <Dashboard /> : <LocationDashboardPage />} />
          <Route path="/inventory" element={<InventoryPage />} />
          <Route path="/resources" element={<ResourcesPage />} />
          <Route path="/alerts" element={<AlertsPage />} />
          <Route path="/deliveries" element={<DeliveriesPage />} />
          <Route path="/requests" element={<RequestsPage />} />
          <Route path="/forecasts" element={<AdminOnly><ForecastsPage /></AdminOnly>} />
          <Route path="/planning" element={<AdminOnly><PlanningPage /></AdminOnly>} />
          <Route path="/procurement" element={<AdminOnly><ProcurementPage /></AdminOnly>} />
          <Route path="/users" element={<AdminOnly><UsersPage /></AdminOnly>} />
          <Route path="*" element={<div className="text-slate-600">Page not found.</div>} />
        </Routes>
      </main>
    </div>
  );
}
