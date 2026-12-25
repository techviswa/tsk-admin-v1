import { useEffect, useState } from 'react';
import api, { formatApiError } from '@/lib/api';

const labels = { TABLE: 'Dine-in at a table', TOKEN: 'Token / counter', PICKUP: 'Pickup', DELIVERY: 'Delivery' };
export default function FulfillmentModeControls({ business }) {
  const businessId = business?.id;
  const [policy, setPolicy] = useState(null);
  const [draft, setDraft] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [reload, setReload] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setPolicy(null); setDraft(null); setError(''); setBusy(false);
    if (businessId) api.get(`/businesses/${businessId}/fulfillment-modes`, { signal: controller.signal })
      .then(({ data }) => { if (!controller.signal.aborted) { setPolicy(data); setDraft(data.modes); } })
      .catch(err => { if (!controller.signal.aborted) setError(formatApiError(err)); });
    return () => controller.abort();
  }, [businessId, reload]);
  const save = async () => {
    setBusy(true); setError('');
    try {
      const { data } = await api.put(`/businesses/${business.id}/fulfillment-modes`, { modes: draft, version: policy.version });
      setPolicy(data); setDraft(data.modes);
    } catch (err) { setError(formatApiError(err)); }
    finally { setBusy(false); }
  };
  if (!business) return <section className="rounded-lg border bg-white p-5 space-y-3" aria-label="Order types">
    <h2 className="font-semibold">Order types</h2>
    <p className="text-sm text-zinc-500">Choose a restaurant at the top to set which kinds of orders its POS takes.</p>
    <div className="flex flex-wrap gap-5">{Object.entries(labels).map(([key, label]) => <label className="flex gap-2 items-center" key={key}>
      <input type="checkbox" disabled checked={false} />{label}
    </label>)}</div>
    <p className="text-sm" role="status">No restaurant chosen yet.</p>
  </section>;
  return <section className="rounded-lg border bg-white p-5 space-y-3" aria-label="Order types" key={business.id}>
    <h2 className="font-semibold">Order types</h2>
    <p className="text-sm text-zinc-500">Which kinds of orders {business.name}'s POS can take. Past bills are not affected.</p>
    {error && <p role="alert">{error}</p>}
    {!policy && !error && <p className="text-sm text-zinc-500">Loading…</p>}
    {draft && <>
      <div className="flex flex-wrap gap-5">{Object.entries(labels).map(([key, label]) => <label className="flex gap-2 items-center" key={key}>
        <input type="checkbox" checked={draft[key]} disabled={busy || !policy.connected} onChange={event => setDraft(current => ({ ...current, [key]: event.target.checked }))} />{label}
      </label>)}</div>
      {!Object.values(draft).some(Boolean) && <p role="status">Nothing is ticked, so the POS could not take any new orders.</p>}
      <p className="text-sm" role="status">{!policy.connected ? 'This restaurant is not linked to a POS yet.' : policy.sync_status === 'confirmed' ? '✓ The POS is using these settings.' : policy.sync_status === 'default' ? 'All four are allowed (the standard setting).' : 'Saved. Waiting for the POS to confirm; this usually takes a few seconds.'}</p>
      <button className="inline-flex h-9 items-center rounded-md border border-zinc-200 bg-white px-3 text-sm font-medium hover:bg-zinc-50 disabled:opacity-50" type="button" disabled={busy || !policy.connected || (policy.sync_status !== 'default' && JSON.stringify(draft) === JSON.stringify(policy.modes))} onClick={save}>{busy ? 'Saving…' : 'Save order types'}</button>
    </>}
    <button className="inline-flex h-9 items-center rounded-md px-3 text-sm text-zinc-600 hover:bg-zinc-50 ml-2" type="button" disabled={busy} onClick={() => setReload(n => n + 1)}>Check again</button>
  </section>;
}
