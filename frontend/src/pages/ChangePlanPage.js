import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import api, { formatApiError } from '@/lib/api';
import { useAuth } from '@/contexts/AuthContext';
import { useBusiness } from '@/components/layout/DashboardLayout';
import { hasPlatformPermission } from '@/lib/permissions';
import { subscriptionStatusLabel } from '@/lib/wording';
import { FEATURE_LABELS, LIMIT_LABELS } from '@/pages/BusinessControlPage';
import { formatRupees } from '@/pages/NewBusinessWizard';
import Stepper from '@/components/Stepper';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { ArrowRight, CheckCircle2, Loader2, Minus, Plus, AlertTriangle } from 'lucide-react';

const STEPS = ['Choose plan', 'Check changes', 'Done'];
const limitText = (value) => (value === null || value === 'unlimited' ? 'Unlimited' : value === 'unset' ? 'Not set' : Number(value).toLocaleString('en-IN'));
const price = (plan, cycle) => {
  const amount = Number(plan?.pricing?.[cycle]);
  if (amount > 0) return `${formatRupees(amount)}/${cycle === 'yearly' ? 'year' : 'month'}`;
  return plan?.slug === 'free' ? 'Free' : 'Price agreed by hand';
};

export default function ChangePlanPage() {
  const { user } = useAuth();
  const { businesses, selectedBusiness, selectBusiness } = useBusiness();
  const canChange = hasPlatformPermission(user, 'subscriptions.write');
  const [businessId, setLocalBusinessId] = useState(() => new URLSearchParams(window.location.search).get('business') || selectedBusiness?.id || '');
  // The page and the picker at the top always show the same restaurant.
  const setBusinessId = (id) => { setLocalBusinessId(id); const match = businesses.find(b => b.id === id); if (match && match.id !== selectedBusiness?.id) selectBusiness(match); };
  useEffect(() => { if (selectedBusiness?.id) setLocalBusinessId(selectedBusiness.id); }, [selectedBusiness?.id]);
  const [plans, setPlans] = useState([]);
  const [planId, setPlanId] = useState('');
  const [cycle, setCycle] = useState('monthly');
  const [step, setStep] = useState(0);
  const [preview, setPreview] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [delivery, setDelivery] = useState(null);
  const [payment, setPayment] = useState(null);
  const [copied, setCopied] = useState(false);
  const timer = useRef(null);

  useEffect(() => {
    api.get('/plans').then(({ data }) => setPlans((data || []).filter(p => p.is_active !== false && p.status !== 'archived'))).catch(() => setPlans([]));
    return () => clearInterval(timer.current);
  }, []);
  useEffect(() => { setStep(0); setPreview(null); setPlanId(''); setDelivery(null); setPayment(null); setError(''); }, [businessId]);

  const loadPreview = async () => {
    setBusy(true); setError('');
    try {
      const { data } = await api.get(`/subscriptions/business/${businessId}/plan-preview`, { params: { plan_id: planId } });
      setPreview(data);
      setStep(1);
    } catch (err) { setError(formatApiError(err)); } finally { setBusy(false); }
  };

  const watchDelivery = () => {
    let tries = 0;
    clearInterval(timer.current);
    const check = async () => {
      tries += 1;
      try {
        const { data } = await api.get(`/businesses/${businessId}/pos-control`);
        if (data.in_sync) { setDelivery({ state: 'done', text: 'The POS is running the new plan.' }); clearInterval(timer.current); }
        else if (!data.live?.available) { setDelivery({ state: 'waiting', text: "The POS isn't answering right now. The new plan is saved and will reach it automatically." }); }
        else setDelivery({ state: 'waiting', text: 'Waiting for the POS to switch over…' });
      } catch { /* a failed check is retried */ }
      if (tries >= 30) clearInterval(timer.current);
    };
    check();
    timer.current = setInterval(check, 4000);
  };

  const confirm = async () => {
    setBusy(true); setError('');
    try {
      if (preview.subscription) await api.put(`/subscriptions/${preview.subscription.id}`, { plan_id: planId, billing_cycle: cycle });
      else await api.post('/subscriptions', { business_id: businessId, plan_id: planId, billing_cycle: cycle, status: 'active' });
      setStep(2);
      if (preview.pos_linked) watchDelivery(); else setDelivery({ state: 'done', text: 'Saved. This business is not linked to a POS yet; the plan applies once it is.' });
    } catch (err) { setError(formatApiError(err)); } finally { setBusy(false); }
  };

  // Someone who pays automatically moves over by paying for the new plan; until then nothing changes.
  const createPaymentLink = async () => {
    setBusy(true); setError(''); setCopied(false);
    try {
      const { data } = await api.post('/billing/checkout', { business_id: businessId, plan_slug: preview.target_plan.slug, billing_cycle: cycle });
      setPayment(data);
      setStep(2);
    } catch (err) { setError(formatApiError(err)); } finally { setBusy(false); }
  };
  const copyLink = async () => {
    try { await navigator.clipboard.writeText(payment.short_url); setCopied(true); } catch { setCopied(false); }
  };

  if (!canChange) {
    return <Card><CardContent className="p-8 text-sm text-zinc-600">Only Taskoora staff who manage subscriptions can change plans.</CardContent></Card>;
  }
  const target = plans.find(p => p.id === planId);
  const autoPay = Boolean(preview?.subscription?.auto_pay);
  const samePlan = Boolean(preview) && preview.current_plan?.id === preview.target_plan.id;
  const sameDeal = samePlan && preview.subscription?.billing_cycle === cycle;
  const payable = Number(target?.pricing?.[cycle]) > 0;

  return (
    <div className="max-w-3xl space-y-6" data-testid="change-plan-page">
      <div>
        <h1 className="text-2xl font-heading font-semibold text-zinc-950 tracking-tight">Change a plan</h1>
        <p className="text-sm text-zinc-500 mt-1">See exactly what a business gains or loses before you switch, then watch the POS apply it.</p>
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <Select value={businessId} onValueChange={setBusinessId}>
          <SelectTrigger className="w-72" aria-label="Business"><SelectValue placeholder="Choose a business" /></SelectTrigger>
          <SelectContent>{businesses.map(b => <SelectItem key={b.id} value={b.id}>{b.name}</SelectItem>)}</SelectContent>
        </Select>
        {businessId && <Stepper steps={STEPS} current={step} onSelect={step < 2 ? setStep : undefined} />}
      </div>

      {error && <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-700">{error}</p>}
      {!businessId && <Card><CardContent className="p-8 text-center text-sm text-zinc-500">Choose the business whose plan you want to change.</CardContent></Card>}

      {businessId && step === 0 && (
        <>
          <div className="flex gap-2">
            {[['monthly', 'Monthly'], ['yearly', 'Yearly']].map(([value, label]) => (
              <button key={value} type="button" onClick={() => setCycle(value)} className={`rounded-md border px-3 py-1.5 text-sm ${cycle === value ? 'border-blue-600 bg-blue-50 text-blue-900' : 'border-zinc-200'}`}>{label} billing</button>
            ))}
          </div>
          <div className="grid gap-3 sm:grid-cols-2" role="radiogroup" aria-label="New plan">
            {plans.map(p => (
              <button key={p.id} type="button" role="radio" aria-checked={planId === p.id} disabled={!p.pos_plan} onClick={() => setPlanId(p.id)}
                className={`rounded-lg border p-4 text-left disabled:opacity-50 ${planId === p.id ? 'border-blue-600 bg-blue-50 ring-1 ring-blue-600' : 'border-zinc-200 hover:border-zinc-300'}`}>
                <p className="font-medium text-zinc-900">{p.name}</p>
                <p className="text-sm text-zinc-700 mt-1">{price(p, cycle)}</p>
                {!p.pos_plan && <p className="text-xs text-amber-700 mt-1">Not available in the POS</p>}
              </button>
            ))}
          </div>
          <div className="flex justify-end"><Button onClick={loadPreview} disabled={!planId || busy} className="bg-blue-600 hover:bg-blue-700">{busy ? 'Checking…' : 'See what changes'}<ArrowRight className="h-4 w-4 ml-1.5" /></Button></div>
        </>
      )}

      {businessId && step === 1 && preview && (
        <>
          <Card className="shadow-sm"><CardContent className="p-5 space-y-4" data-testid="plan-preview">
            <div className="flex flex-wrap items-center gap-2 text-sm">
              <span className="rounded-md bg-zinc-100 px-2 py-1">{preview.current_plan?.name || 'No plan'}{preview.subscription ? ` · ${subscriptionStatusLabel(preview.subscription.status)}` : ''}</span>
              <ArrowRight className="h-4 w-4 text-zinc-400" />
              <span className="rounded-md bg-blue-50 text-blue-900 px-2 py-1 font-medium">{preview.target_plan.name} · {price(target, cycle)}</span>
            </div>
            {autoPay && (
              <p className="rounded-md border border-blue-200 bg-blue-50 p-3 text-sm text-blue-900" data-testid="auto-pay-info">
                {sameDeal ? 'This customer already pays for this plan automatically. There is nothing to change.'
                  : !payable ? 'This customer pays automatically, and this plan has no online price. Cancel their subscription first, then give them this plan.'
                    : `This customer pays automatically. They get a payment link for the new price, and the plan switches when they pay. The old automatic payment then stops. The new period starts on that day, and unused days on the old plan are not refunded automatically.`}
              </p>
            )}
            {samePlan && !autoPay && <p className="text-sm text-zinc-600">This is already the business's plan. Confirming only changes the billing to {cycle}.</p>}
            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <p className="text-sm font-medium text-emerald-800 mb-1">Gains in the POS</p>
                {preview.gained.length ? preview.gained.map(key => <p key={key} className="text-sm flex items-center gap-1.5"><Plus className="h-3.5 w-3.5 text-emerald-600" />{FEATURE_LABELS[key] || key}</p>) : <p className="text-sm text-zinc-500">Nothing new</p>}
              </div>
              <div>
                <p className="text-sm font-medium text-red-800 mb-1">Loses in the POS</p>
                {preview.lost.length ? preview.lost.map(key => <p key={key} className="text-sm flex items-center gap-1.5"><Minus className="h-3.5 w-3.5 text-red-600" />{FEATURE_LABELS[key] || key}</p>) : <p className="text-sm text-zinc-500">Nothing</p>}
              </div>
            </div>
            {preview.limits.some(l => l.before !== l.after) && (
              <div>
                <p className="text-sm font-medium text-zinc-900 mb-1">Limits</p>
                {preview.limits.filter(l => l.before !== l.after).map(l => <p key={l.key} className="text-sm text-zinc-700">{LIMIT_LABELS[l.key] || l.key}: {limitText(l.before)} → <span className="font-medium">{limitText(l.after)}</span></p>)}
              </div>
            )}
            {(preview.overrides_kept > 0 || preview.addons_kept > 0) && <p className="text-xs text-zinc-500">Kept as they are: {preview.overrides_kept} manual override(s) and {preview.addons_kept} add-on(s). Change them in Features & limits.</p>}
            {preview.lost.length > 0 && <p className="text-sm text-amber-800 flex items-start gap-2"><AlertTriangle className="h-4 w-4 mt-0.5 shrink-0" />Staff lose access to these screens in the POS as soon as it applies. Their data is kept and returns if the plan is upgraded again.</p>}
            {!preview.available_in_pos && preview.pos_linked && <p className="text-sm text-red-700">This plan has no POS equivalent, so it cannot be given to a business that uses the POS.</p>}
          </CardContent></Card>
          <div className="flex justify-between">
            <Button variant="outline" onClick={() => setStep(0)}>Back</Button>
            {autoPay
              ? <Button onClick={createPaymentLink} disabled={busy || sameDeal || !payable || (!preview.available_in_pos && preview.pos_linked)} className="bg-blue-600 hover:bg-blue-700" data-testid="create-payment-link">{busy ? 'Creating link…' : 'Create payment link'}</Button>
              : <Button onClick={confirm} disabled={busy || (!preview.available_in_pos && preview.pos_linked)} className="bg-blue-600 hover:bg-blue-700" data-testid="confirm-plan">{busy ? 'Switching…' : `Switch to ${preview.target_plan.name}`}</Button>}
          </div>
        </>
      )}

      {businessId && step === 2 && payment && (
        <Card className="shadow-sm"><CardContent className="p-6 space-y-3" data-testid="payment-link">
          <p className="flex items-center gap-2 font-medium text-zinc-900"><CheckCircle2 className="h-5 w-5 text-emerald-600" />Payment link ready for {preview?.target_plan.name}</p>
          <p className="text-sm text-zinc-700">Send this link to the owner. Their current plan stays as it is until they pay.</p>
          <p className="rounded-md border bg-zinc-50 p-3 text-sm break-all"><a href={payment.short_url} target="_blank" rel="noreferrer" className="text-blue-700 underline">{payment.short_url}</a></p>
          <div className="flex gap-2 pt-2">
            <Button onClick={copyLink} className="bg-blue-600 hover:bg-blue-700">{copied ? 'Copied' : 'Copy link'}</Button>
            <Button variant="outline" asChild><Link to="/subscriptions">Back to Subscriptions</Link></Button>
          </div>
        </CardContent></Card>
      )}

      {businessId && step === 2 && !payment && (
        <Card className="shadow-sm"><CardContent className="p-6 space-y-3">
          <p className="flex items-center gap-2 font-medium text-zinc-900"><CheckCircle2 className="h-5 w-5 text-emerald-600" />Plan changed to {preview?.target_plan.name}</p>
          {delivery && <p className="flex items-center gap-2 text-sm text-zinc-700">{delivery.state === 'done' ? <CheckCircle2 className="h-4 w-4 text-emerald-600" /> : <Loader2 className="h-4 w-4 animate-spin text-blue-600" />}{delivery.text}</p>}
          <div className="flex gap-2 pt-2">
            <Button variant="outline" asChild><Link to="/business-control">Open Features & limits</Link></Button>
            <Button variant="outline" asChild><Link to="/subscriptions">Back to Subscriptions</Link></Button>
          </div>
        </CardContent></Card>
      )}
    </div>
  );
}
