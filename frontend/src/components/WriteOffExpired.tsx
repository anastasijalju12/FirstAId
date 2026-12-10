import { useState } from "react";
import { api } from "../api/client";
import type { ExpiredWriteOffResult } from "../api/types";
import { Button, ErrorBox, Loading, Modal, Table, Td, fmtDate, fmtNum, useLoad } from "./ui";

export type WriteOffScope = { location_id?: number; resource_id?: number; batch_ids?: number[] };

/** Shows the expired stock that would be written off (preview), and writes it off on confirmation. */
export function WriteOffExpiredDialog({ scope, onClose, onDone }: {
  scope: WriteOffScope; onClose: () => void; onDone: (r: ExpiredWriteOffResult) => void;
}) {
  const preview = useLoad(() => api.get<ExpiredWriteOffResult>("/inventory/expired-write-off", scope), [JSON.stringify(scope)]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const items = preview.data?.items ?? [];
  const confirm = () => {
    setBusy(true);
    setError(null);
    api.post<ExpiredWriteOffResult>("/inventory/expired-write-off", scope)
      .then(onDone)
      .catch((e: Error) => setError(e.message))
      .finally(() => setBusy(false));
  };
  return (
    <Modal title="Write off expired stock" onClose={onClose}>
      <Loading loading={preview.loading} />
      <ErrorBox error={preview.error ?? error} />
      {preview.data && items.length === 0 && <p className="text-sm text-slate-600">Nothing expired to write off.</p>}
      {items.length > 0 && (
        <div className="space-y-3">
          <p className="text-sm text-slate-600">
            The unreserved stock of these expired batches will be set to 0 with an adjustment noted "Expired write-off".
            It is not recorded as consumption, so it does not affect forecasts.
          </p>
          <Table head={["Resource", "Batch", "Location", "Expired", "Write off", "Reserved (kept)"]}>
            {items.map((i) => (
              <tr key={`${i.location_id}-${i.batch_id}`}>
                <Td className="font-medium">{i.resource_name}</Td>
                <Td>{i.batch_number}</Td>
                <Td>{i.location_name}</Td>
                <Td>{fmtDate(i.expiry_date)}</Td>
                <Td>{fmtNum(i.quantity)} {i.unit}</Td>
                <Td>{i.reserved_kept ? `${fmtNum(i.reserved_kept)} ${i.unit}` : "—"}</Td>
              </tr>
            ))}
          </Table>
          {preview.data!.reserved_kept_total > 0 && (
            <p className="text-xs text-amber-700">Reserved quantity is not written off; release the reservation first.</p>
          )}
          <div className="flex justify-end gap-2">
            <Button variant="secondary" onClick={onClose}>Cancel</Button>
            <Button variant="danger" onClick={confirm} disabled={busy || preview.data!.total_quantity === 0}>
              Write off {fmtNum(preview.data!.total_quantity)} units
            </Button>
          </div>
        </div>
      )}
    </Modal>
  );
}

export function writeOffNotice(r: ExpiredWriteOffResult): string {
  if (!r.items.length || !r.total_quantity) return "Nothing expired to write off.";
  const kept = r.reserved_kept_total ? ` ${r.reserved_kept_total} reserved units were kept.` : "";
  return `Written off ${r.total_quantity} expired units from ${r.items.length} batch${r.items.length === 1 ? "" : "es"}.${kept}`;
}
