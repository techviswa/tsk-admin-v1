import { useEffect, useState } from 'react';
import api, { formatApiError } from '@/lib/api';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';

export const PAYMENT_METHODS = [['upi', 'UPI'], ['bank_transfer', 'Bank transfer'], ['cash', 'Cash'], ['cheque', 'Cheque'], ['card', 'Card'], ['other', 'Other']];
const PAID_STATUSES = ['active', 'renewal', 'past_due'];
const selectClass = 'flex h-9 w-full rounded-md border border-zinc-200 bg-white px-3 text-sm';
const today = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`; };
export const inDate = value => (value ? new Date(value).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' }) : '-');

function addMonths(date, months) {
  const next = new Date(date);
  const day = next.getDate();
  next.setDate(1);
  next.setMonth(next.getMonth() + months);
  next.setDate(Math.min(day, new Date(next.getFullYear(), next.getMonth() + 1, 0).getDate()));
  return next;
}

// Mirrors the server rule: a renewal of the same plan continues from the current end; anything else starts on the payment day.
export function paidUntilAfter(sub, planId, cycle, paidOn) {
  const renewing = planId === sub.plan_id && cycle === sub.billing_cycle && PAID_STATUSES.includes(sub.status) && sub.current_period_end;
  const start = renewing ? new Date(sub.current_period_end) : new Date(paidOn || today());
  return addMonths(start, cycle === 'yearly' ? 12 : 1);
}

const rupees = value => `₹${Number(value || 0).toLocaleString('en-IN')}`;
// A business whose POS stays closed until its first payment: is that payment the small fee that starts a trial or demo?
export const awaitsAccessFee = sub => sub?.status === 'pending_payment' && ['trial', 'demo'].includes(sub?.awaiting_payment?.kind);

export function awaitingPaymentText(sub) {
  const owed = sub?.awaiting_payment || {};
  if (owed.kind === 'trial') return `POS closed. Waiting for ${rupees(owed.amount)} to start the trial`;
  if (owed.kind === 'demo') return `POS closed. Waiting for ${rupees(owed.amount)} to open the demo`;
  return owed.amount ? `POS closed. Waiting for the first payment of ${rupees(owed.amount)}` : 'POS closed. Waiting for the first payment';
}

export function RecordPaymentDialog({ sub, plans, onClose, onSaved }) {
  const [form, setForm] = useState(null);
  const [saving, setSaving] = useState(false);
  const paidPlans = plans.filter(p => p.slug !== 'free');
  const feeDue = awaitsAccessFee(sub);
  const isDemo = sub?.awaiting_payment?.kind === 'demo';

  useEffect(() => {
    if (!sub) { setForm(null); return; }
    const plan = plans.find(p => p.id === sub.plan_id);
    const cycle = sub.billing_cycle || 'monthly';
    const fee = awaitsAccessFee(sub);
    setForm({ plan_id: sub.plan_id || '', billing_cycle: cycle, amount: String(fee ? sub.awaiting_payment.amount : plan?.pricing?.[cycle] || ''),
              method: 'upi', reference: '', paid_on: today(), note: '', purpose: fee ? 'access_fee' : 'plan' });
  }, [sub, plans]);

  if (!sub || !form) return null;
  const set = patch => setForm(current => {
    const next = { ...current, ...patch };
    if ('purpose' in patch) {
      if (patch.purpose === 'access_fee') next.plan_id = sub.plan_id;
      const plan = plans.find(p => p.id === next.plan_id);
      next.amount = String(patch.purpose === 'access_fee' ? sub.awaiting_payment.amount : plan?.pricing?.[next.billing_cycle] || '');
    } else if ('plan_id' in patch || 'billing_cycle' in patch) {
      const plan = plans.find(p => p.id === next.plan_id);
      next.amount = String(plan?.pricing?.[next.billing_cycle] || next.amount);
    }
    return next;
  });
  const amount = Number(form.amount);
  const startsAccess = feeDue && form.purpose === 'access_fee';
  const feeTooSmall = startsAccess && amount < Number(sub.awaiting_payment.amount);
  const valid = form.plan_id && amount > 0 && form.method && form.paid_on && !feeTooSmall;
  const trialDays = Number(plans.find(p => p.id === sub.plan_id)?.trial_days) || 14;
  const trialEnds = new Date(Date.now() + trialDays * 86400000);

  const save = async () => {
    setSaving(true);
    try {
      const { data } = await api.post(`/subscriptions/${sub.id}/payments`, { ...form, amount, paid_on: form.paid_on });
      const opened = data.payment.purpose === 'access_fee';
      toast.success(opened
        ? `Receipt ${data.payment.receipt_number} recorded. The POS is open for ${sub.business_name}${data.payment.period_end ? `; the trial runs until ${inDate(data.payment.period_end)}` : ''}.`
        : `Receipt ${data.payment.receipt_number} recorded. ${sub.business_name} is paid until ${inDate(data.payment.period_end)}.`);
      onSaved(data.payment);
    } catch (err) { toast.error(formatApiError(err)); }
    finally { setSaving(false); }
  };

  return (
    <Dialog open onOpenChange={open => { if (!open) onClose(); }}>
      <DialogContent data-testid="record-payment-dialog" className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Record a payment: {sub.business_name}</DialogTitle>
          <DialogDescription>For money received outside Razorpay, such as UPI, bank transfer or cash. It renews the plan and gives a receipt number.</DialogDescription>
        </DialogHeader>
        {sub.status === 'pending_payment' && (
          <p className="text-sm text-amber-900 bg-amber-50 border border-amber-200 rounded-md p-3" data-testid="awaiting-payment-note">{awaitingPaymentText(sub)}. Recording it opens the POS for the owner.</p>
        )}
        <div className="grid grid-cols-2 gap-3">
          {feeDue && (
            <div className="space-y-1.5 col-span-2">
              <Label htmlFor="pay-purpose">This payment is for</Label>
              <select id="pay-purpose" className={selectClass} value={form.purpose} onChange={e => set({ purpose: e.target.value })}>
                <option value="access_fee">{isDemo ? `Opening the demo (${rupees(sub.awaiting_payment.amount)})` : `Starting the ${trialDays}-day trial (${rupees(sub.awaiting_payment.amount)})`}</option>
                {!isDemo && <option value="plan">The plan's full price (skip the trial)</option>}
              </select>
            </div>
          )}
          <div className="space-y-1.5 col-span-2 sm:col-span-1">
            <Label htmlFor="pay-plan">Plan</Label>
            <select id="pay-plan" className={selectClass} value={form.plan_id} disabled={startsAccess} onChange={e => set({ plan_id: e.target.value })}>
              <option value="">Choose…</option>
              {(startsAccess ? plans.filter(p => p.id === sub.plan_id) : paidPlans).map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
            </select>
          </div>
          <div className="space-y-1.5 col-span-2 sm:col-span-1">
            <Label htmlFor="pay-cycle">Pays for</Label>
            <select id="pay-cycle" className={selectClass} value={form.billing_cycle} disabled={startsAccess} onChange={e => set({ billing_cycle: e.target.value })}>
              <option value="monthly">1 month</option>
              <option value="yearly">1 year</option>
            </select>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="pay-amount">Amount received (₹)</Label>
            <Input id="pay-amount" inputMode="decimal" value={form.amount} onChange={e => set({ amount: e.target.value })} />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="pay-date">Received on</Label>
            <Input id="pay-date" type="date" max={today()} value={form.paid_on} onChange={e => set({ paid_on: e.target.value })} />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="pay-method">How</Label>
            <select id="pay-method" className={selectClass} value={form.method} onChange={e => set({ method: e.target.value })}>
              {PAYMENT_METHODS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="pay-ref">{form.method === 'cash' ? 'Reference (optional)' : 'UTR / reference'}</Label>
            <Input id="pay-ref" value={form.reference} maxLength={80} onChange={e => set({ reference: e.target.value })} placeholder={form.method === 'upi' ? '12-digit UTR' : ''} />
          </div>
          <div className="space-y-1.5 col-span-2">
            <Label htmlFor="pay-note">Note (optional)</Label>
            <Input id="pay-note" value={form.note} maxLength={500} onChange={e => set({ note: e.target.value })} />
          </div>
        </div>
        {feeTooSmall && <p className="text-sm text-red-700">The payment that opens the POS is {rupees(sub.awaiting_payment.amount)} or more.</p>}
        {form.plan_id && (
          <p className="text-sm text-zinc-700 bg-zinc-50 rounded-md p-3" data-testid="paid-until-preview">
            {startsAccess
              ? (isDemo ? <>After saving, the POS opens for {sub.business_name} on the Free plan.</>
                : <>After saving, the POS opens for {sub.business_name} and the trial runs until <span className="font-medium">{inDate(trialEnds)}</span>.</>)
              : <>After saving, {sub.business_name} is paid until <span className="font-medium">{inDate(paidUntilAfter(sub, form.plan_id, form.billing_cycle, form.paid_on))}</span>.</>}
          </p>
        )}
        <DialogFooter className="gap-2 sm:gap-0">
          <Button variant="outline" onClick={onClose}>Cancel</Button>
          <Button className="bg-blue-600 hover:bg-blue-700" disabled={!valid || saving} onClick={save}>{saving ? 'Saving…' : 'Record payment'}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export function ExtendTrialDialog({ sub, onClose, onSaved }) {
  const [days, setDays] = useState('7');
  const [reason, setReason] = useState('');
  const [saving, setSaving] = useState(false);
  useEffect(() => { setDays('7'); setReason(''); }, [sub]);
  if (!sub) return null;
  const count = Number(days);
  const valid = Number.isInteger(count) && count >= 1 && count <= 90;
  const save = async () => {
    setSaving(true);
    try {
      const { data } = await api.post(`/subscriptions/${sub.id}/extend-trial`, { days: count, reason });
      toast.success(`${sub.business_name}'s trial now ends on ${inDate(data.trial_end)}.`);
      onSaved();
    } catch (err) { toast.error(formatApiError(err)); }
    finally { setSaving(false); }
  };
  return (
    <Dialog open onOpenChange={open => { if (!open) onClose(); }}>
      <DialogContent data-testid="extend-trial-dialog" className="sm:max-w-sm">
        <DialogHeader>
          <DialogTitle>Extend {sub.business_name}'s trial</DialogTitle>
          <DialogDescription>
            {sub.trial_end ? `The trial ${new Date(sub.trial_end) > new Date() ? 'ends' : 'ended'} on ${inDate(sub.trial_end)}.` : 'This trial has no end date yet.'} Extra days count from then, or from today if it has already ended.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div className="space-y-1.5">
            <Label htmlFor="trial-days">Extra days (1 to 90)</Label>
            <Input id="trial-days" inputMode="numeric" value={days} onChange={e => setDays(e.target.value)} />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="trial-reason">Reason (optional)</Label>
            <Input id="trial-reason" value={reason} onChange={e => setReason(e.target.value)} placeholder="e.g. owner was travelling" />
          </div>
        </div>
        <DialogFooter className="gap-2 sm:gap-0">
          <Button variant="outline" onClick={onClose}>Cancel</Button>
          <Button className="bg-blue-600 hover:bg-blue-700" disabled={!valid || saving} onClick={save}>{saving ? 'Saving…' : 'Extend trial'}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

// A plain printable receipt for a payment recorded by hand. Not a tax invoice: GST invoices come once Taskoora's GSTIN is set.
export function printReceipt(payment, businessName) {
  const win = window.open('', '_blank', 'width=640,height=760');
  if (!win) { toast.error('Allow pop-ups to print the receipt'); return; }
  const method = (PAYMENT_METHODS.find(([value]) => value === payment.method) || [null, payment.method])[1];
  const rows = [
    ['Receipt number', payment.receipt_number], ['Received from', businessName], ['Received on', inDate(payment.paid_on)],
    ['Amount', `₹${Number(payment.amount).toLocaleString('en-IN', { minimumFractionDigits: 2 })}`], ['Paid by', method],
    ['Reference', payment.reference || '-'], ['For', `${payment.plan_name || payment.plan_slug} plan, ${payment.billing_cycle === 'yearly' ? '1 year' : '1 month'}`],
    ['Period', `${inDate(payment.period_start)} to ${inDate(payment.period_end)}`],
  ];
  const esc = text => String(text ?? '').replace(/[&<>"]/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[ch]));
  win.document.write(`<!DOCTYPE html><html><head><title>${esc(payment.receipt_number)}</title><style>
    body{font-family:system-ui,sans-serif;color:#18181b;max-width:520px;margin:40px auto;padding:0 16px}
    h1{font-size:20px;margin:0}p{margin:4px 0;color:#52525b;font-size:13px}table{width:100%;border-collapse:collapse;margin-top:24px}
    td{padding:8px 0;border-bottom:1px solid #e4e4e7;font-size:14px}td:first-child{color:#71717a;width:40%}.foot{margin-top:28px;font-size:12px}
  </style></head><body><h1>Taskoora: payment receipt</h1><p>contact@taskoora.com · +91 79938 87666</p>
  <table>${rows.map(([k, v]) => `<tr><td>${esc(k)}</td><td>${esc(v)}</td></tr>`).join('')}</table>
  <p class="foot">This receipt confirms the payment. It is not a tax invoice.</p></body></html>`);
  win.document.close();
  win.focus();
  win.print();
}
