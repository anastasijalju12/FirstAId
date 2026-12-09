import { useEffect, useState } from "react";
import { api } from "./client";
import type { Location, Resource, Supplier } from "./types";

/** Reference data used by filters and forms (resources, locations, suppliers). */
export function useLookups() {
  const [resources, setResources] = useState<Resource[]>([]);
  const [locations, setLocations] = useState<Location[]>([]);
  const [suppliers, setSuppliers] = useState<Supplier[]>([]);
  const [version, setVersion] = useState(0);
  useEffect(() => {
    api.get<Resource[]>("/resources", { limit: 500 }).then(setResources).catch(() => setResources([]));
    api.get<Location[]>("/locations").then(setLocations).catch(() => setLocations([]));
    api.get<Supplier[]>("/suppliers").then(setSuppliers).catch(() => setSuppliers([]));
  }, [version]);
  return {
    resources,
    locations,
    suppliers,
    refresh: () => setVersion((v) => v + 1),
    resourceOptions: resources.map((r) => ({ value: r.id, label: `${r.name} (${r.code})${r.is_active ? "" : " – inactive"}` })),
    locationOptions: locations.map((l) => ({ value: l.id, label: l.name })),
    supplierOptions: suppliers.map((s) => ({ value: s.id, label: s.name })),
  };
}
