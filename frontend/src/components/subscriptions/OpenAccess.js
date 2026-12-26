import { useEffect, useState } from 'react';
import api, { formatApiError } from '@/lib/api';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Copy, Gift, HandCoins, Link2 } from 'lucide-react';
import { awaitingPaymentText, inDate, RecordPaymentDialog } from '@/components/subscriptions/BillingDialogs';

// A business whose POS is closed for want of a payment: waiting for the first one, or its time has run out.
export const CLOSED_STATUSES = ['pending_payment', 'expired', 'past_due'];
export const posIsClosed = sub => CLOSED_STATUSES.includes(sub?.status);

export function closedText(sub) {
  if (sub?.status === 'pending_payment') return awaitingPaymentText(sub);
  if (sub?.status === 'past_due') return 'Payment is overdue';
  return 'The trial or paid time has ended. The POS is read-only: old bills can be seen, new ones cannot be made';
}

const selectClass = 'flex h-9 w-full rounded-md border border-zinc-200 bg-white px-3 text-sm';

export function FreeAccessDialog({ sub, plans, onClose, onSaved }) {
  const plan = (plans || []).find(p => p.id === sub?.plan_id);
  const isFree = plan?.slug === 'free';
  const [kind, setKind] = useState('trial');
  const [days, setDays] = useState('14');
  const [reason, setReason] = useState('');
  const [saving, setSaving] = useState(false);
  useEffect(() => { setKind('trial'); setDays(String(plan?.trial_days || 14)); setReason(''); }, [sub?.id, plan?.trial_days]);
  if (!sub) return null;
  const count = Number(days);
  const valid = Number.isInteger(count) && count >= 1 && count <= 366 && reason.trim().length >= 5;
  const until = new Date(Date.now() + (Number.isFinite(count) ? count : 0) * 86400000);
  const save = async () => {
    setSaving(true);
    try {
      const { data } = await api.post(`/subscriptions/${sub.id}/grant-access`, { kind, days: count, reason: reason.trim() });
      const end = data.trial_end || data.current_period_end;
      toast.success(`The POS is open for ${sub.business_name}${end ? ` until ${inDate(end)}` : ''}. No payment was recorded.`);
      onSaved(data);
    } catch (err) { toast.error(formatApiError(err)); }
    finally { setSaving(false); }
  };
  return (
    <Dialog open onOpenChange={open => { if (!open) onClose(); }}>
      <DialogContent data-testid="free-access-dialog" className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Give access without payment: {sub.business_name}</DialogTitle>
          <DialogDescription>Opens the POS now and records no money. Your name and the reason are kept in the activity log.</DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          {!isFree && (
            <div className="space-y-1.5">
              <Label htmlFor="free-kind">What to give</Label>
              <select id="free-kind" className={selectClass} value={kind} onChange={e => setKind(e.target.value)}>
                <option value="trial">A free trial of the {plan?.name || 'chosen'} plan</option>
                <option value="complimentary">The {plan?.name || 'chosen'} plan itself, free of charge</option>
              </select>
            </div>
          )}
          {!isFree && (
            <div className="space-y-1.5">
              <Label htmlFor="free-days">For how many days (1 to 366)</Label>
              <Input id="free-days" inputMode="numeric" value={days} onChange={e => setDays(e.target.value)} />
            </div>
          )}
          <div className="space-y-1.5">
            <Label htmlFor="free-reason">Reason</Label>
            <Input id="free-reason" value={reason} maxLength={300} onChange={e => setReason(e.target.value)} placeholder="e.g. launch partner, first month free" />
          </div>
        </div>
        <p className="text-sm text-zinc-700 bg-zinc-50 rounded-md p-3" data-testid="free-access-preview">
          {isFree ? <>After saving, the POS opens for {sub.business_name} on the Free plan, with no end date.</>
            : <>After saving, the POS opens for {sub.business_name} until <span className="font-medium">{inDate(until)}</span>. After that it becomes read-only unless a payment is recorded or you give more time.</>}
        </p>
        <DialogFooter className="gap-2 sm:gap-0">
          <Button variant="outline" onClick={onClose}>Cancel</Button>
          <Button className="bg-blue-600 hover:bg-blue-700" disabled={!valid || saving} onClick={save}>{saving ? 'Opening…' : 'Open the POS for free'}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

// The three ways to open a closed POS, always shown together so none of them can be missed.
export function OpenAccessOptions({ sub, plans, onChanged }) {
  const [link, setLink] = useState(sub?.pending_checkout?.short_url || null);
  const [busy, setBusy] = useState(false);
  const [paying, setPaying] = useState(false);
  const [gifting, setGifting] = useState(false);
  useEffect(() => { setLink(sub?.pending_checkout?.short_url || null); }, [sub?.id, sub?.pending_checkout?.short_url]);
  if (!sub) return null;
  const plan = (plans || []).find(p => p.id === sub.plan_id);
  const canLink = Number(plan?.pricing?.[sub.billing_cycle || 'monthly']) > 0;
  const copy = async (url) => {
    if (navigator.clipboard) await navigator.clipboard.writeText(url).catch(() => {});
    toast.success('Payment link copied. Send it to the owner.');
  };
  const createLink = async () => {
    setBusy(true);
    try {
      const { data } = await api.post('/billing/checkout', { business_id: sub.business_id, plan_slug: plan.slug, billing_cycle: sub.billing_cycle || 'monthly' });
      setLink(data.short_url);
      await copy(data.short_url);
    } catch (err) { toast.error(formatApiError(err)); }
    finally { setBusy(false); }
  };
  return (
    <div className="space-y-3" data-testid="open-access-options">
      <p className="text-sm text-amber-900 bg-amber-50 border border-amber-200 rounded-md p-3">{closedText(sub)}. Choose one of these to open it:</p>
      <div className="grid gap-2 sm:grid-cols-3">
        <button type="button" disabled={!canLink || busy} onClick={createLink} data-testid="open-access-link"
          className="rounded-lg border border-zinc-200 p-3 text-left hover:border-blue-400 disabled:opacity-50 disabled:hover:border-zinc-200">
          <Link2 className="h-4 w-4 text-blue-600" />
          <p className="mt-2 text-sm font-medium text-zinc-900">{busy ? 'Creating link…' : link ? 'New payment link' : 'Send a payment link'}</p>
          <p className="mt-0.5 text-xs text-zinc-500">{canLink ? 'The owner pays online. The POS opens by itself.' : 'Not available for this plan.'}</p>
        </button>
        <button type="button" onClick={() => setPaying(true)} data-testid="open-access-record"
          className="rounded-lg border border-zinc-200 p-3 text-left hover:border-blue-400">
          <HandCoins className="h-4 w-4 text-blue-600" />
          <p className="mt-2 text-sm font-medium text-zinc-900">Record a payment</p>
          <p className="mt-0.5 text-xs text-zinc-500">You already received UPI, cash or a bank transfer.</p>
        </button>
        <button type="button" onClick={() => setGifting(true)} data-testid="open-access-free"
          className="rounded-lg border border-zinc-200 p-3 text-left hover:border-blue-400">
          <Gift className="h-4 w-4 text-blue-600" />
          <p className="mt-2 text-sm font-medium text-zinc-900">Give access without payment</p>
          <p className="mt-0.5 text-xs text-zinc-500">A free trial, or the plan free for a number of days.</p>
        </button>
      </div>
      {link && (
        <div className="flex items-center gap-2 rounded-md border bg-white p-3 text-sm" data-testid="open-access-link-url">
          <a href={link} target="_blank" rel="noreferrer" className="flex-1 break-all text-blue-700 underline">{link}</a>
          <Button variant="outline" size="sm" onClick={() => copy(link)}><Copy className="h-3.5 w-3.5 mr-1.5" />Copy</Button>
        </div>
      )}
      {paying && <RecordPaymentDialog sub={sub} plans={plans || []} onClose={() => setPaying(false)} onSaved={() => { setPaying(false); onChanged?.(); }} />}
      {gifting && <FreeAccessDialog sub={sub} plans={plans || []} onClose={() => setGifting(false)} onSaved={() => { setGifting(false); onChanged?.(); }} />}
    </div>
  );
}

// The same choices in a dialog, for a business picked from a list. Loads the subscription itself.
export function OpenAccessDialog({ business, onClose, onChanged }) {
  const [sub, setSub] = useState(null);
  const [plans, setPlans] = useState([]);
  const [state, setState] = useState('loading');
  const businessId = business?.id;
  useEffect(() => {
    if (!businessId) return undefined;
    let live = true;
    setState('loading'); setSub(null);
    Promise.all([api.get('/subscriptions', { params: { business_id: businessId } }), api.get('/plans')])
      .then(([subs, planList]) => {
        if (!live) return;
        setPlans(planList.data || []);
        setSub((subs.data || [])[0] || null);
        setState('ready');
      })
      .catch(err => { if (live) { toast.error(formatApiError(err)); setState('failed'); } });
    return () => { live = false; };
  }, [businessId]);
  if (!business) return null;
  return (
    <Dialog open onOpenChange={open => { if (!open) onClose(); }}>
      <DialogContent data-testid="open-access-dialog" className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Open the POS for {business.name}</DialogTitle>
          <DialogDescription>The owner cannot sign in to the POS until one of these is done.</DialogDescription>
        </DialogHeader>
        {state === 'loading' && <p className="text-sm text-zinc-500">Loading…</p>}
        {state === 'failed' && <p className="text-sm text-red-700">Could not load this restaurant's plan. Close this and try again.</p>}
        {state === 'ready' && !sub && <p className="text-sm text-zinc-700">This restaurant has no plan yet. Choose one under Subscriptions first.</p>}
        {state === 'ready' && sub && posIsClosed(sub) && <OpenAccessOptions sub={sub} plans={plans} onChanged={() => { onChanged?.(); onClose(); }} />}
        {state === 'ready' && sub && !posIsClosed(sub) && <p className="text-sm text-emerald-800 bg-emerald-50 border border-emerald-200 rounded-md p-3">The POS is already open for this restaurant.</p>}
        <DialogFooter><Button variant="outline" onClick={onClose}>Close</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
