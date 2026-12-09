import { BrowserRouter, NavLink, Route, Routes } from "react-router-dom";
import AlertsPage from "./pages/Alerts";
import Dashboard from "./pages/Dashboard";
import ForecastsPage from "./pages/Forecasts";
import InventoryPage from "./pages/Inventory";
import ProcurementPage from "./pages/Procurement";
import ResourcesPage from "./pages/Resources";

const NAV = [
  { to: "/", label: "Dashboard" },
  { to: "/inventory", label: "Inventory" },
  { to: "/resources", label: "Resources" },
  { to: "/forecasts", label: "Forecasts" },
  { to: "/alerts", label: "Alerts & Recommendations" },
  { to: "/procurement", label: "Suppliers & Procurement" },
];

export default function App() {
  return (
    <BrowserRouter>
      <div className="flex min-h-screen">
        <aside className="w-60 shrink-0 border-r border-slate-200 bg-white">
          <div className="px-5 py-5">
            <div className="text-lg font-bold text-slate-900">FirstAId</div>
            <div className="text-xs text-slate-500">Medical resource planning</div>
          </div>
          <nav className="flex flex-col gap-0.5 px-3">
            {NAV.map((n) => (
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
                {n.label}
              </NavLink>
            ))}
          </nav>
        </aside>
        <main className="min-w-0 flex-1 p-6">
          <Routes>
            <Route path="/" element={<Dashboard />} />
            <Route path="/inventory" element={<InventoryPage />} />
            <Route path="/resources" element={<ResourcesPage />} />
            <Route path="/forecasts" element={<ForecastsPage />} />
            <Route path="/alerts" element={<AlertsPage />} />
            <Route path="/procurement" element={<ProcurementPage />} />
            <Route path="*" element={<div className="text-slate-600">Page not found.</div>} />
          </Routes>
        </main>
      </div>
    </BrowserRouter>
  );
}
