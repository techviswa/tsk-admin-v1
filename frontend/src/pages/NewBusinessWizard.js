import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import api, { formatApiError } from '@/lib/api';
import { useAuth } from '@/contexts/AuthContext';
import { useBusiness } from '@/components/layout/DashboardLayout';
import { hasPlatformPermission } from '@/lib/permissions';
import Stepper from '@/components/Stepper';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { CheckCircle2, Circle, Copy, Eye, EyeOff, Loader2, Wand2, XCircle } from 'lucide-react';
import ShopDetailsFields, { EMPTY_SHOP_DETAILS, filledShopDetails, shopDetailsProblem } from '@/components/ShopDetailsFields';
import { OpenAccessOptions } from '@/components/subscriptions/OpenAccess';
import { toast } from 'sonner';

const TYPES = [
  ['restaurant', 'Restaurant'], ['cafe', 'Café'], ['retail', 'Retail shop'], ['salon', 'Salon'],
  ['pharmacy', 'Pharmacy'], ['supermarket', 'Supermarket'], ['custom', 'Other'],
];
const STEPS = ['Business', 'Shop details', 'Owner login', 'Plan', 'Review'];
const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export const formatRupees = (value) => new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 0 }).format(Number(value || 0));

export function generatePassword() {
  const words = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789';
  const bytes = new Uint32Array(12);
  window.crypto.getRandomValues(bytes);
  return Array.from(bytes, n => words[n % words.length]).join('');
}

export function passwordProblem(password) {
  if (!password) return 'Set a password for the owner';
  if (password.length < 8) return 'Use at least 8 characters';
  if (!/[A-Za-z]/.test(password) || !/\d/.test(password)) return 'Mix letters and numbers';
  return '';
}

function ProgressRow({ state, label, detail }) {
  const icon = state === 'done' ? <CheckCircle2 className="h-5 w-5 text-emerald-600" />
    : state === 'working' ? <Loader2 className="h-5 w-5 text-blue-600 animate-spin" />
    : state === 'failed' ? <XCircle className="h-5 w-5 text-red-600" />
    : <Circle className="h-5 w-5 text-zinc-300" />;
  return (
    <li className="flex items-start gap-3 py-2">
      {icon}
      <div><p className="text-sm font-medium text-zinc-900">{label}</p>{detail && <p className="text-xs text-zinc-500">{detail}</p>}</div>
    </li>
  );
}

export default function NewBusinessWizard() {
  const navigate = useNavigate();
  const { user } = useAuth();
  const { refreshBusinesses, selectBusiness } = useBusiness();
  const canChoosePlan = hasPlatformPermission(user, 'subscriptions.write');
  const [step, setStep] = useState(0);
  const [form, setForm] = useState({ name: '', type: 'restaurant', owner_name: '', owner_email: '', owner_password: '', plan_id: '', start: 'trial', billing_cycle: 'monthly' });
  const [showPassword, setShowPassword] = useState(false);
  const [plans, setPlans] = useState([]);
  const [progress, setProgress] = useState(null);
  const [created, setCreated] = useState(null);
  // What the owner email means: a new login, an existing owner (needs confirming), or not allowed.
  const [ownerCheck, setOwnerCheck] = useState(null);
  const [confirmOwner, setConfirmOwner] = useState(false);
  // Pay before access: the POS stays closed until the first payment (the trial fee, or the plan's price).
  const [payFirst, setPayFirst] = useState({ on: false, fee: 9 });
  const [subscription, setSubscription] = useState(null);
  const [shop, setShop] = useState(EMPTY_SHOP_DETAILS);
  const polling = useRef(null);

  useEffect(() => {
    api.get('/plans').then(({ data }) => {
      const usable = (data || []).filter(plan => plan.is_active !== false && plan.status !== 'archived' && plan.pos_plan);
      setPlans(usable);
      const starter = usable.find(plan => plan.slug === 'starter') || usable[0];
      if (starter) setForm(f => (f.plan_id ? f : { ...f, plan_id: starter.id }));
    }).catch(() => setPlans([]));
    api.get('/auth/config').then(({ data }) => setPayFirst({ on: Boolean(data?.payment_before_access), fee: Number(data?.trial_access_fee) || 9 })).catch(() => {});
    return () => clearInterval(polling.current);
  }, []);

  const set = (key) => (event) => {
    if (key === 'owner_email') { setOwnerCheck(null); setConfirmOwner(false); }
    setForm(f => ({ ...f, [key]: event.target.value }));
  };
  const plan = plans.find(p => p.id === form.plan_id);
  const problems = [
    [!form.name.trim() && 'Enter the business name'],
    [shopDetailsProblem(shop)],
    [!form.owner_name.trim() && "Enter the owner's name", !EMAIL.test(form.owner_email.trim()) && 'Enter a valid email', passwordProblem(form.owner_password)],
    [canChoosePlan && !form.plan_id && 'Choose a plan'],
    [],
  ].map(list => list.filter(Boolean));
  const next = async () => {
    if (problems[step].length) { toast.error(problems[step][0]); return; }
    if (step === 2 && hasPlatformPermission(user, 'businesses.write')) {
      let check = ownerCheck;
      if (!check) {
        try {
          ({ data: check } = await api.get('/businesses/owner-email-check', { params: { email: form.owner_email.trim() } }));
        } catch (err) { toast.error(formatApiError(err)); return; }
        setOwnerCheck(check);
      }
      if (check.status === 'not_allowed') return;
      if (check.status === 'existing_owner' && !confirmOwner) { toast.error("Confirm that this business belongs to the same owner, or use a different email"); return; }
    }
    setStep(s => Math.min(STEPS.length - 1, s + 1));
  };

  const watchPos = (businessId) => {
    let tries = 0;
    clearInterval(polling.current);
    polling.current = setInterval(async () => {
      tries += 1;
      try {
        const { data } = await api.get(`/businesses/${businessId}`);
        const status = data.pos_provisioning_status;
        if (status === 'synced' || data.pos_external_id) {
          setProgress(p => ({ ...p, pos: 'done', posDetail: p.awaitingPayment ? 'The POS account is ready. The owner can sign in once the first payment is received.' : 'The owner can now sign in to the POS app.' }));
          clearInterval(polling.current);
        } else if (status === 'failed') {
          setProgress(p => ({ ...p, pos: 'failed', posDetail: data.pos_provisioning_error || 'The POS did not accept the new account. Retry from the Businesses page.' }));
          clearInterval(polling.current);
        } else if (status === 'not_configured') {
          setProgress(p => ({ ...p, pos: 'skipped', posDetail: 'The admin panel is not connected to a POS, so no POS account was made.' }));
          clearInterval(polling.current);
        } else if (tries > 40) {
          setProgress(p => ({ ...p, pos: 'working', posDetail: 'Still waiting for the POS. This continues in the background; check the Businesses page later.' }));
          clearInterval(polling.current);
        }
      } catch { /* keep waiting; a single failed check is not a failure */ }
    }, 3000);
  };

  const create = async () => {
    setProgress({ business: 'working', plan: 'waiting', pos: 'waiting' });
    let business;
    try {
      const { data } = await api.post('/businesses', {
        name: form.name.trim(), type: form.type, plan: 'starter',
        owner_name: form.owner_name.trim(), owner_email: form.owner_email.trim(), owner_password: form.owner_password,
        confirm_existing_owner: confirmOwner,
        ...(Object.keys(filledShopDetails(shop)).length ? { shop_details: filledShopDetails(shop) } : {}),
      });
      business = data;
      setCreated(data);
      setProgress(p => ({ ...p, business: 'done', pos: 'working', posDetail: 'Creating the POS account and owner login…' }));
    } catch (err) {
      setProgress({ business: 'failed', businessDetail: formatApiError(err) });
      return;
    }
    if (canChoosePlan && form.plan_id) {
      setProgress(p => ({ ...p, plan: 'working' }));
      try {
        const { data: sub } = await api.post('/subscriptions', { business_id: business.id, plan_id: form.plan_id, status: form.start, billing_cycle: form.billing_cycle });
        setSubscription(sub || null);
        const owed = sub?.status === 'pending_payment' ? (sub.awaiting_payment || {}) : null;
        setProgress(p => ({ ...p, plan: 'done', awaitingPayment: Boolean(owed), planDetail: owed
          ? (owed.kind === 'paid'
            ? `${plan?.name} plan saved. The POS stays closed until the first payment${owed.amount ? ` of ${formatRupees(owed.amount)}` : ''} is received.`
            : `${plan?.name} ${owed.kind === 'demo' ? 'demo' : 'trial'} saved. The POS stays closed until ${formatRupees(owed.amount)} is received.`)
          : form.start === 'trial' ? `${plan?.name} trial started (${plan?.trial_days || 14} days).` : `${plan?.name} plan started, billed ${form.billing_cycle}.` }));
      } catch (err) {
        setProgress(p => ({ ...p, plan: 'failed', planDetail: `${formatApiError(err)} You can set the plan later in Subscriptions.` }));
      }
    } else {
      setProgress(p => ({ ...p, plan: 'done', planDetail: 'Starts on the Starter plan. Taskoora staff can change it later.' }));
    }
    refreshBusinesses?.();
    watchPos(business.id);
  };

  // After a payment is recorded or free access is given: read the plan again and say that the POS is open.
  const accessChanged = async () => {
    try {
      const { data } = await api.get('/subscriptions', { params: { business_id: created.id } });
      const sub = (data || [])[0];
      if (!sub) return;
      setSubscription(sub);
      if (sub.status !== 'pending_payment') {
        const end = sub.trial_end || sub.current_period_end;
        setProgress(p => ({ ...p, awaitingPayment: false,
          planDetail: `${plan?.name} plan: the POS is open${end ? ` until ${new Date(end).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' })}` : ''}.`,
          posDetail: p.pos === 'done' ? 'The owner can now sign in to the POS app.' : p.posDetail }));
      }
    } catch (err) { toast.error(formatApiError(err)); }
  };

  const copyLogin = () => {
    navigator.clipboard?.writeText(`Taskoora POS login\nEmail: ${form.owner_email.trim()}\nPassword: ${form.owner_password}`);
    toast.success('Login details copied. Share them with the owner privately.');
  };

  if (progress) {
    const finished = progress.business === 'failed' || ['done', 'failed', 'skipped'].includes(progress.pos);
    return (
      <div className="max-w-2xl space-y-6" data-testid="new-business-progress">
        <div><h1 className="text-2xl font-heading font-semibold text-zinc-950">Setting up {form.name}</h1><p className="text-sm text-zinc-500 mt-1">Keep this page open for a moment. You can leave at any time; setup continues on its own.</p></div>
        <Card className="shadow-sm"><CardContent className="p-5">
          <ul className="divide-y divide-zinc-100">
            <ProgressRow state={progress.business} label="Business saved in AdminCore" detail={progress.businessDetail} />
            <ProgressRow state={progress.plan} label="Plan" detail={progress.planDetail} />
            <ProgressRow state={progress.pos === 'skipped' ? 'done' : progress.pos} label="POS account and owner login" detail={progress.posDetail} />
          </ul>
        </CardContent></Card>
        {progress.business === 'failed' && <Button variant="outline" onClick={() => setProgress(null)}>Go back and fix</Button>}
        {created && (
          <Card className="shadow-sm border-blue-200 bg-blue-50/40"><CardContent className="p-5 space-y-3">
            {subscription?.status === 'pending_payment' && (
              <div className="space-y-2 rounded-md border border-amber-200 bg-white p-4" data-testid="wizard-open-access">
                <p className="text-sm font-medium text-zinc-900">Open the POS for {form.name}</p>
                <OpenAccessOptions plans={plans} onChanged={accessChanged}
                  sub={{ ...subscription, business_id: created.id, business_name: form.name, plan_id: subscription.plan_id || form.plan_id, billing_cycle: subscription.billing_cycle || form.billing_cycle }} />
                <p className="text-xs text-zinc-500">You can also do this later: Businesses → {form.name} → Open the POS.</p>
              </div>
            )}
            <p className="text-sm font-medium text-zinc-900">Next steps</p>
            <div className="flex flex-wrap gap-2">
              <Button variant="outline" onClick={copyLogin}><Copy className="h-4 w-4 mr-1.5" />Copy owner's login</Button>
              <Button variant="outline" onClick={() => { selectBusiness?.(created); navigate('/outlets'); }}>Add outlets</Button>
              <Button variant="outline" onClick={() => { selectBusiness?.(created); navigate('/business-control'); }}>Review features & limits</Button>
              <Button onClick={() => { selectBusiness?.(created); navigate('/'); }}>{finished ? `Open ${form.name}` : `Open ${form.name} now`}</Button>
            </div>
          </CardContent></Card>
        )}
      </div>
    );
  }

  return (
    <div className="max-w-3xl space-y-6" data-testid="new-business-wizard">
      <div>
        <h1 className="text-2xl font-heading font-semibold text-zinc-950 tracking-tight">Add a restaurant</h1>
        <p className="text-sm text-zinc-500 mt-1">Five short steps. At the end the owner gets a POS login and the plan is set up.</p>
      </div>
      <Stepper steps={STEPS} current={step} onSelect={setStep} />

      <Card className="shadow-sm"><CardContent className="p-6 space-y-5">
        {step === 0 && (
          <>
            <div className="space-y-1.5"><Label htmlFor="nb-name">Business name</Label><Input id="nb-name" autoFocus value={form.name} onChange={set('name')} placeholder="e.g. Bheemas Cafe" /></div>
            <div className="space-y-1.5">
              <Label>What kind of business?</Label>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                {TYPES.map(([value, label]) => (
                  <button key={value} type="button" onClick={() => setForm(f => ({ ...f, type: value }))}
                    className={`rounded-md border px-3 py-2 text-sm text-left ${form.type === value ? 'border-blue-600 bg-blue-50 text-blue-900' : 'border-zinc-200 hover:border-zinc-300'}`}>{label}</button>
                ))}
              </div>
            </div>
          </>
        )}

        {step === 1 && (
          <>
            <p className="text-sm text-zinc-600">These are printed on the restaurant's bills and sent to the POS. Fill in what you have now; the owner can add the rest later in POS Settings.</p>
            <ShopDetailsFields value={shop} onChange={setShop} idPrefix="nb-shop" />
          </>
        )}

        {step === 2 && (
          <>
            <p className="text-sm text-zinc-600">The owner uses this email and password to sign in to the POS app. You can share them after setup.</p>
            <div className="grid gap-4 sm:grid-cols-2">
              <div className="space-y-1.5"><Label htmlFor="nb-owner">Owner's name</Label><Input id="nb-owner" value={form.owner_name} onChange={set('owner_name')} /></div>
              <div className="space-y-1.5"><Label htmlFor="nb-email">Owner's email</Label><Input id="nb-email" type="email" value={form.owner_email} onChange={set('owner_email')} /></div>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="nb-pass">Password</Label>
              <div className="flex gap-2">
                <div className="relative flex-1">
                  <Input id="nb-pass" type={showPassword ? 'text' : 'password'} value={form.owner_password} onChange={set('owner_password')} className="pr-10" />
                  <button type="button" onClick={() => setShowPassword(v => !v)} aria-label={showPassword ? 'Hide password' : 'Show password'} className="absolute right-2 top-1/2 -translate-y-1/2 text-zinc-400">{showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}</button>
                </div>
                <Button type="button" variant="outline" onClick={() => { setForm(f => ({ ...f, owner_password: generatePassword() })); setShowPassword(true); }}><Wand2 className="h-4 w-4 mr-1.5" />Create one</Button>
              </div>
              <p className={`text-xs ${form.owner_password && passwordProblem(form.owner_password) ? 'text-amber-700' : 'text-zinc-500'}`}>{form.owner_password ? (passwordProblem(form.owner_password) || 'Good password') : 'At least 8 characters, with letters and numbers.'}</p>
            </div>
            {ownerCheck?.status === 'not_allowed' && (
              <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800" data-testid="owner-not-allowed">
                This email already belongs to someone who isn't an owner, such as a manager or staff member of another business, or Taskoora staff. Making them an owner would change what they can do everywhere, so please use a different email.
              </p>
            )}
            {ownerCheck?.status === 'existing_owner' && (
              <div className="rounded-md border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900 space-y-2" data-testid="owner-exists">
                <p>{ownerCheck.owner_name || 'This person'} already owns {ownerCheck.businesses?.length ? ownerCheck.businesses.join(', ') : 'another business'} on Taskoora. If this business is theirs too, it will be added to the same account.</p>
                <label className="flex items-center gap-2 font-medium">
                  <input type="checkbox" checked={confirmOwner} onChange={e => setConfirmOwner(e.target.checked)} />
                  Yes, add this business to {ownerCheck.owner_name || 'their'} account
                </label>
              </div>
            )}
          </>
        )}

        {step === 3 && (
          canChoosePlan ? (
            <>
              <div className="grid gap-3 sm:grid-cols-2" role="radiogroup" aria-label="Plan">
                {plans.map(p => (
                  <button key={p.id} type="button" role="radio" aria-checked={form.plan_id === p.id} onClick={() => setForm(f => ({ ...f, plan_id: p.id }))}
                    className={`rounded-lg border p-4 text-left ${form.plan_id === p.id ? 'border-blue-600 bg-blue-50 ring-1 ring-blue-600' : 'border-zinc-200 hover:border-zinc-300'}`}>
                    <p className="font-medium text-zinc-900">{p.name}</p>
                    <p className="text-sm text-zinc-700 mt-1">{Number(p.pricing?.monthly) > 0 ? `${formatRupees(p.pricing.monthly)}/month` : p.slug === 'free' ? 'Free' : 'Price agreed by hand'}</p>
                    {p.description && <p className="text-xs text-zinc-500 mt-1 line-clamp-2">{p.description}</p>}
                  </button>
                ))}
              </div>
              <div className="grid gap-4 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <Label>Start with</Label>
                  <div className="flex gap-2">
                    {[['trial', payFirst.on ? `Trial, ${formatRupees(payFirst.fee)} to start${plan?.trial_days ? ` (${plan.trial_days} days)` : ''}` : `Free trial${plan?.trial_days ? ` (${plan.trial_days} days)` : ''}`],
                      ['active', payFirst.on ? 'Paid plan, first payment before access' : 'Paid from today']].map(([value, label]) => (
                      <button key={value} type="button" onClick={() => setForm(f => ({ ...f, start: value }))} className={`flex-1 rounded-md border px-3 py-2 text-sm ${form.start === value ? 'border-blue-600 bg-blue-50 text-blue-900' : 'border-zinc-200'}`}>{label}</button>
                    ))}
                  </div>
                </div>
                <div className="space-y-1.5">
                  <Label>Billing</Label>
                  <div className="flex gap-2">
                    {[['monthly', 'Monthly'], ['yearly', 'Yearly']].map(([value, label]) => (
                      <button key={value} type="button" onClick={() => setForm(f => ({ ...f, billing_cycle: value }))} className={`flex-1 rounded-md border px-3 py-2 text-sm ${form.billing_cycle === value ? 'border-blue-600 bg-blue-50 text-blue-900' : 'border-zinc-200'}`}>{label}</button>
                    ))}
                  </div>
                </div>
              </div>
            </>
          ) : <p className="text-sm text-zinc-600">New businesses start on the Starter plan. Taskoora staff can upgrade it later.</p>
        )}
        {step === 3 && canChoosePlan && payFirst.on && (
          <p className="text-sm text-amber-900 bg-amber-50 border border-amber-200 rounded-md p-3" data-testid="pay-first-note">
            The POS stays closed until the first payment is received: {formatRupees(payFirst.fee)} for a trial or demo, or the plan's price for a paid start. On the next screen you can send a payment link, record a payment, or give access without payment.
          </p>
        )}

        {step === 4 && (
          <dl className="grid gap-x-6 gap-y-3 sm:grid-cols-2 text-sm" data-testid="new-business-review">
            <div><dt className="text-zinc-500">Business</dt><dd className="font-medium text-zinc-900">{form.name} · {TYPES.find(t => t[0] === form.type)?.[1]}</dd></div>
            <div><dt className="text-zinc-500">Owner</dt><dd className="font-medium text-zinc-900">{form.owner_name} · {form.owner_email}</dd></div>
            <div><dt className="text-zinc-500">Plan</dt><dd className="font-medium text-zinc-900">{canChoosePlan ? `${plan?.name || '—'} · ${form.start === 'trial' ? (payFirst.on ? `trial, ${formatRupees(payFirst.fee)} to start` : 'free trial') : (payFirst.on ? 'paid, first payment before access' : 'paid')} · ${form.billing_cycle}` : 'Starter'}</dd></div>
            <div className="sm:col-span-2"><dt className="text-zinc-500">Shop details</dt><dd className="font-medium text-zinc-900">{[shop.phone, shop.address, shop.gst && `GSTIN ${shop.gst.toUpperCase()}`, shop.fssai && `FSSAI ${shop.fssai}`].filter(Boolean).join(' · ') || 'None entered. The owner can add them in POS Settings.'}</dd></div>
            <div><dt className="text-zinc-500">POS</dt><dd className="font-medium text-zinc-900">A POS account and owner login are created automatically</dd></div>
          </dl>
        )}
      </CardContent></Card>

      <div className="flex items-center justify-between">
        {step === 0 ? <Button variant="ghost" asChild><Link to="/businesses">Cancel</Link></Button> : <Button variant="outline" onClick={() => setStep(s => s - 1)}>Back</Button>}
        {step < STEPS.length - 1
          ? <Button onClick={next} className="bg-blue-600 hover:bg-blue-700">Continue</Button>
          : <Button onClick={create} className="bg-blue-600 hover:bg-blue-700" data-testid="create-business">Create {form.name || 'business'}</Button>}
      </div>
    </div>
  );
}
