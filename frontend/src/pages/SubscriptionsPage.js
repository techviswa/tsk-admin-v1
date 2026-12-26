import { useState, useEffect } from 'react';
import api, { formatApiError } from '@/lib/api';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Table, TableSkeletonRows, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { Sheet, SheetContent, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Label } from '@/components/ui/label';
import { Input } from '@/components/ui/input';
import { Card, CardContent } from '@/components/ui/card';
import { Progress } from '@/components/ui/progress';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu';
import { useNavigate } from 'react-router-dom';
import { useBusiness } from '@/components/layout/DashboardLayout';
import { PLAN_WORDS, subscriptionStatusLabel } from '@/lib/wording';
import { formatRupees } from '@/pages/NewBusinessWizard';
import { useAuth } from '@/contexts/AuthContext';
import { hasPlatformPermission } from '@/lib/permissions';
import { MoreHorizontal, ArrowUpDown, XCircle, PlayCircle, Gift, PauseCircle, MapPin, Users, Blocks, Plug, Building2, CalendarDays, Link2, IndianRupee, HandCoins, CalendarPlus, Printer } from 'lucide-react';
import { FreeAccessDialog, CLOSED_STATUSES } from '@/components/subscriptions/OpenAccess';
import { awaitingPaymentText, RecordPaymentDialog, ExtendTrialDialog, printReceipt, inDate, PAYMENT_METHODS } from '@/components/subscriptions/BillingDialogs';

const STATUS_COLORS = {
  active: 'bg-emerald-100 text-emerald-700 border-emerald-200',
  trial: 'bg-blue-100 text-blue-700 border-blue-200',
  expired: 'bg-red-100 text-red-700 border-red-200',
  cancelled: 'bg-zinc-100 text-zinc-600 border-zinc-200',
  suspended: 'bg-amber-100 text-amber-700 border-amber-200',
  pending_payment: 'bg-amber-100 text-amber-800 border-amber-200',
};

const LIFECYCLE_TEXT = {
  off: 'Off. Trials and unpaid plans only end when you change them (or Razorpay does).',
  trials: 'Trials end by themselves on their end date.',
  all: 'Trials and unpaid plans end by themselves.',
};

function UsageBar({ label, used, max, icon: Icon }) {
  const unlimited = max === 'unlimited';
  const numericMax = unlimited ? 999 : Number(max || 0);
  const pct = unlimited ? (used > 0 ? 5 : 0) : numericMax > 0 ? Math.min((used / numericMax) * 100, 100) : 0;
  const isOver = !unlimited && numericMax > 0 && used > numericMax;
  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between text-xs">
        <span className="flex items-center gap-1.5 text-zinc-600"><Icon className="h-3 w-3" />{label}</span>
        <span className={`font-medium ${isOver ? 'text-red-600' : 'text-zinc-900'}`}>
          {used} / {unlimited ? '\u221e' : numericMax}
        </span>
      </div>
      <Progress value={pct} className={`h-1.5 ${isOver ? '[&>div]:bg-red-500' : '[&>div]:bg-blue-500'}`} />
    </div>
  );
}

export default function SubscriptionsPage() {
  const navigate = useNavigate();
  const { businesses } = useBusiness();
  const [subscriptions, setSubscriptions] = useState([]);
  const [plans, setPlans] = useState([]);
  const [loading, setLoading] = useState(true);
  const [sheetOpen, setSheetOpen] = useState(false);
  const [editingSub, setEditingSub] = useState(null);
  const [entitlements, setEntitlements] = useState(null);
  const [detailBizId, setDetailBizId] = useState(null);
  const [form, setForm] = useState({ plan_id: '', billing_cycle: 'monthly', status: 'active' });
  const [billing, setBilling] = useState(null);
  const { user } = useAuth();
  const [lifecycle, setLifecycle] = useState(null);
  const [lifecycleRunning, setLifecycleRunning] = useState(false);
  const [payingSub, setPayingSub] = useState(null);
  const [extendingSub, setExtendingSub] = useState(null);
  const [giftingSub, setGiftingSub] = useState(null);

  useEffect(() => {
    api.get('/subscriptions/lifecycle/config').then(({ data }) => setLifecycle(data)).catch(() => setLifecycle(null));
  }, []);

  const runLifecycle = async () => {
    setLifecycleRunning(true);
    try {
      const { data } = await api.post('/subscriptions/lifecycle/run');
      const changed = Number(data?.changed || 0);
      const failed = Number(data?.failed || 0);
      if (failed) toast.error(`${failed} subscription(s) could not be updated because the POS did not answer. They will be retried.`);
      else toast.success(changed ? `${changed} subscription(s) updated` : 'Checked: nothing needed to change');
      refresh();
    } catch (err) { toast.error(formatApiError(err)); }
    finally { setLifecycleRunning(false); }
  };

  useEffect(() => {
    const fetchData = async () => {
      try {
        const [subsRes, plansRes] = await Promise.all([api.get('/subscriptions'), api.get('/plans')]);
        setSubscriptions(subsRes.data);
        setPlans(plansRes.data);
      } catch (err) { toast.error('Failed to load subscriptions'); }
      finally { setLoading(false); }
    };
    fetchData();
  }, []);

  const refresh = async () => {
    const { data } = await api.get('/subscriptions');
    setSubscriptions(data);
  };

  const openEdit = (sub) => {
    setEditingSub(sub);
    setForm({ plan_id: sub.plan_id, billing_cycle: sub.billing_cycle, status: sub.status });
    setSheetOpen(true);
  };

  const viewEntitlements = async (bizId) => {
    try {
      const { data } = await api.get(`/businesses/${bizId}/entitlements`);
      setEntitlements(data);
      setDetailBizId(bizId);
    } catch { toast.error('Could not load what this business can use'); }
  };

  const handleUpdate = async (e) => {
    e.preventDefault();
    if (!editingSub) return;
    try {
      await api.put(`/subscriptions/${editingSub.id}`, form);
      toast.success('Subscription updated');
      setSheetOpen(false);
      refresh();
    } catch (err) { toast.error(formatApiError(err)); }
  };

  const [cancelling, setCancelling] = useState(null);
  const cancelSubscription = async (when) => {
    const sub = cancelling;
    try {
      const { data } = await api.post(`/subscriptions/${sub.id}/cancel`, null, { params: { when } });
      toast.success(data.scheduled ? `No further charges. ${sub.business_name} keeps working until ${new Date(data.ends_at).toLocaleDateString('en-IN')}.` : 'Subscription cancelled');
      setCancelling(null);
      refresh();
    } catch (err) { toast.error(formatApiError(err)); }
  };
  const paidUntil = (sub) => ['active', 'renewal', 'past_due'].includes(sub?.status) && sub?.current_period_end && new Date(sub.current_period_end) > new Date() ? sub.current_period_end : null;

  const changeStatus = async (sub, status) => {
    if (status === 'cancelled') { setCancelling(sub); return; }
    try {
      await api.put(`/subscriptions/${sub.id}`, { status });
      toast.success(`Subscription ${status}`);
      refresh();
    } catch (err) { toast.error(formatApiError(err)); }
  };

  const assignPlan = async (bizId) => {
    if (plans.length === 0) { toast.error('No plans available'); return; }
    try {
      await api.post('/subscriptions', { business_id: bizId, plan_id: plans[0].id, billing_cycle: 'monthly', status: 'trial' });
      toast.success('Subscription created');
      refresh();
    } catch (err) { toast.error(formatApiError(err)); }
  };

  // Razorpay: a hosted page where the customer sets up UPI Autopay / card mandate for their plan.
  const createPaymentLink = async (sub) => {
    try {
      const { data } = await api.post('/billing/checkout', { business_id: sub.business_id, plan_slug: sub.plan_slug, billing_cycle: sub.billing_cycle || 'monthly' });
      if (navigator.clipboard) await navigator.clipboard.writeText(data.short_url).catch(() => {});
      window.prompt(`Payment page for ${sub.business_name} (${sub.plan_name}, ${sub.billing_cycle}). Copied if your browser allowed it; send it to the owner:`, data.short_url);
    } catch (err) { toast.error(formatApiError(err)); }
  };

  const viewPayments = async (sub) => {
    try {
      const { data } = await api.get('/billing/payments', { params: { business_id: sub.business_id } });
      setBilling({ sub, payments: data });
    } catch (err) { toast.error(formatApiError(err)); }
  };

  const printReceiptPrompt = (payment, businessName) => toast.success('Payment saved', { action: { label: 'Print receipt', onClick: () => printReceipt(payment, businessName) } });

  const unsubscribedBusinesses = businesses.filter(b => !subscriptions.find(s => s.business_id === b.id));
  const limit = (code, legacyCode) => entitlements?.limits?.[code] ?? entitlements?.limits?.[legacyCode] ?? 0;

  return (
    <div className="space-y-6" data-testid="subscriptions-page">
      <div>
        <h1 className="text-2xl font-heading font-semibold text-zinc-950 tracking-tight">Subscriptions</h1>
        <p className="text-sm text-zinc-500 mt-0.5">Which plan each business is on, when it renews, trials, and what it is using</p>
      </div>

      {lifecycle && (
        <Card className="shadow-sm" data-testid="lifecycle-card">
          <CardContent className="p-4 flex flex-wrap items-center gap-3 justify-between">
            <div className="text-sm">
              <span className="font-medium text-zinc-900">Automatic expiry: </span>
              <span className="text-zinc-700">{LIFECYCLE_TEXT[lifecycle.mode] || lifecycle.mode}</span>
              {lifecycle.mode === 'all' && <span className="text-zinc-500"> · {lifecycle.grace_days}-day grace period</span>}
            </div>
            {hasPlatformPermission(user, 'subscriptions.write') && lifecycle.mode !== 'off' && (
              <Button variant="outline" size="sm" onClick={runLifecycle} disabled={lifecycleRunning}>{lifecycleRunning ? 'Checking…' : 'Run expiry check now'}</Button>
            )}
          </CardContent>
        </Card>
      )}

      {/* Entitlements Detail Panel */}
      {entitlements && detailBizId && (
        <Card className="shadow-sm border-blue-200 bg-blue-50/30">
          <CardContent className="p-5">
            <div className="flex items-center justify-between mb-4">
              <div>
                <h3 className="text-sm font-semibold text-zinc-900 font-heading">
                  Usage & Entitlements: {subscriptions.find(s => s.business_id === detailBizId)?.business_name}
                </h3>
                <div className="flex items-center gap-2 mt-1">
                  <Badge className={`text-xs ${STATUS_COLORS[entitlements.subscription?.status] || ''}`}>{subscriptionStatusLabel(entitlements.subscription?.status)}</Badge>
                  <span className="text-xs text-zinc-500">{entitlements.plan?.name} plan</span>
                  {entitlements.subscription?.trial_end && (
                    <span className="text-xs text-zinc-400 flex items-center gap-1"><CalendarDays className="h-3 w-3" />Trial ends {new Date(entitlements.subscription.trial_end).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' })}</span>
                  )}
                </div>
              </div>
              <Button variant="ghost" size="sm" onClick={() => { setEntitlements(null); setDetailBizId(null); }} className="text-xs">Close</Button>
            </div>
            <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
              <UsageBar label="Outlets" used={entitlements.usage?.outlets || 0} max={limit('outlets.max', 'max_outlets')} icon={MapPin} />
              <UsageBar label="Users" used={entitlements.usage?.users || 0} max={limit('users.max', 'max_users')} icon={Users} />
              <UsageBar label="Modules" used={entitlements.usage?.modules || 0} max={limit('modules.max', 'max_modules')} icon={Blocks} />
              <UsageBar label="Integrations" used={entitlements.usage?.integrations || 0} max={limit('integrations.max', 'max_integrations')} icon={Plug} />
            </div>
          </CardContent>
        </Card>
      )}

      {billing && (
        <Card className="shadow-sm" data-testid="billing-payments">
          <CardContent className="p-5">
            <div className="flex items-center justify-between mb-3">
              <h3 className="text-sm font-semibold text-zinc-900 font-heading">Payments: {billing.sub.business_name}</h3>
              <Button variant="ghost" size="sm" onClick={() => setBilling(null)} className="text-xs">Close</Button>
            </div>
            {billing.payments.length === 0 ? <p className="text-sm text-zinc-500">No payments recorded yet.</p> : (
              <Table>
                <TableHeader><TableRow><TableHead>Date</TableHead><TableHead>Amount</TableHead><TableHead>Period</TableHead><TableHead>Method</TableHead><TableHead>Receipt / payment</TableHead><TableHead /></TableRow></TableHeader>
                <TableBody>
                  {billing.payments.map(row => (
                    <TableRow key={row.payment_id}>
                      <TableCell className="text-xs">{inDate(row.paid_on || row.created_at)}</TableCell>
                      <TableCell className="text-sm font-medium">₹{Number(row.amount).toLocaleString('en-IN', { minimumFractionDigits: 2 })}</TableCell>
                      <TableCell className="text-xs">{inDate(row.period_start)} – {inDate(row.period_end)}</TableCell>
                      <TableCell className="text-xs">{(PAYMENT_METHODS.find(([value]) => value === row.method) || [null, row.method || '-'])[1]}{row.source === 'manual' ? ' (recorded)' : ' (Razorpay)'}</TableCell>
                      <TableCell className="text-xs font-mono">{row.payment_id}{row.invoice_id ? ` / ${row.invoice_id}` : ''}{row.reference ? <span className="block text-zinc-500">Ref {row.reference}</span> : null}</TableCell>
                      <TableCell>{row.source === 'manual' && <Button variant="ghost" size="sm" className="h-7 text-xs gap-1" onClick={() => printReceipt(row, billing.sub.business_name)}><Printer className="h-3 w-3" />Receipt</Button>}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </CardContent>
        </Card>
      )}

      {/* Unsubscribed Businesses */}
      {unsubscribedBusinesses.length > 0 && (
        <Card className="shadow-sm border-amber-200 bg-amber-50/30">
          <CardContent className="p-4">
            <p className="text-sm font-medium text-amber-800 mb-2">Businesses without a subscription</p>
            <div className="flex flex-wrap gap-2">
              {unsubscribedBusinesses.map(b => (
                <Button key={b.id} variant="outline" size="sm" onClick={() => assignPlan(b.id)} className="text-xs gap-1.5 border-amber-300 text-amber-700 hover:bg-amber-100" data-testid={`assign-plan-${b.slug}`}>
                  <Building2 className="h-3 w-3" />{b.name} — Assign Plan
                </Button>
              ))}
            </div>
          </CardContent>
        </Card>
      )}

      {/* Subscriptions Table */}
      <div className="bg-white border border-zinc-200 rounded-lg overflow-hidden shadow-sm">
        <Table>
          <TableHeader>
            <TableRow className="bg-zinc-50 hover:bg-zinc-50">
              <TableHead className="text-xs font-semibold uppercase tracking-widest text-zinc-500">Business</TableHead>
              <TableHead className="text-xs font-semibold uppercase tracking-widest text-zinc-500">Plan</TableHead>
              <TableHead className="text-xs font-semibold uppercase tracking-widest text-zinc-500">Status</TableHead>
              <TableHead className="text-xs font-semibold uppercase tracking-widest text-zinc-500">Billing</TableHead>
              <TableHead className="text-xs font-semibold uppercase tracking-widest text-zinc-500">Renews / ends</TableHead>
              <TableHead className="text-xs font-semibold uppercase tracking-widest text-zinc-500">Price</TableHead>
              <TableHead className="w-10" />
            </TableRow>
          </TableHeader>
          <TableBody>
            {loading ? (
              <TableSkeletonRows columns={7} />
            ) : subscriptions.length === 0 ? (
              <TableRow><TableCell colSpan={7} className="text-center py-12 text-zinc-400">No subscriptions yet</TableCell></TableRow>
            ) : subscriptions.map(sub => (
              <TableRow key={sub.id} className="hover:bg-zinc-50/50" data-testid={`subscription-row-${sub.business_slug}`}>
                <TableCell className="font-medium text-zinc-900 py-3">{sub.business_name}</TableCell>
                <TableCell className="py-3"><Badge variant="outline" className="text-xs">{PLAN_WORDS[sub.plan_slug] || sub.plan_name}</Badge></TableCell>
                <TableCell className="py-3">
                  <Badge className={`text-xs ${STATUS_COLORS[sub.status] || 'bg-zinc-100'}`}>{subscriptionStatusLabel(sub.status)}</Badge>
                  {sub.billing_provider === 'razorpay' && sub.billing_provider_id && <Badge variant="outline" className="text-xs ml-1">auto-pay</Badge>}
                  {sub.cancel_at_period_end && sub.status !== 'cancelled' && sub.current_period_end && <Badge variant="outline" className="text-xs ml-1 border-amber-300 text-amber-800">ends {new Date(sub.current_period_end).toLocaleDateString('en-IN')}</Badge>}
                  {sub.pending_checkout && <Badge variant="outline" className="text-xs ml-1">payment started</Badge>}
                </TableCell>
                <TableCell className="text-zinc-600 py-3 text-sm capitalize">{sub.billing_cycle}</TableCell>
                <TableCell className="text-zinc-500 py-3 text-xs">{sub.status === 'pending_payment' ? awaitingPaymentText(sub) : ['trial', 'trialing'].includes(sub.status) ? (sub.trial_end ? `Trial ends ${inDate(sub.trial_end)}` : 'Trial (no end date)') : inDate(sub.current_period_end)}</TableCell>
                <TableCell className="text-zinc-700 py-3 text-sm font-medium">
                  {Number(sub.plan_pricing?.[sub.billing_cycle]) > 0
                    ? `${formatRupees(sub.plan_pricing[sub.billing_cycle])} a ${sub.billing_cycle === 'yearly' ? 'year' : 'month'}`
                    : sub.plan_slug === 'free' ? 'Free' : 'Price agreed'}
                </TableCell>
                <TableCell className="py-3">
                  <DropdownMenu>
                    <DropdownMenuTrigger asChild><Button variant="ghost" size="icon" className="h-9 w-9"><MoreHorizontal className="h-4 w-4" /></Button></DropdownMenuTrigger>
                    <DropdownMenuContent align="end" className="w-44">
                      <DropdownMenuItem onClick={() => viewEntitlements(sub.business_id)} data-testid={`view-usage-${sub.business_slug}`}><Blocks className="h-3.5 w-3.5 mr-2" />View Usage</DropdownMenuItem>
                      <DropdownMenuItem onClick={() => navigate(`/change-plan?business=${sub.business_id}`)}><ArrowUpDown className="h-3.5 w-3.5 mr-2" />Change plan…</DropdownMenuItem>
                      <DropdownMenuItem onClick={() => openEdit(sub)}><ArrowUpDown className="h-3.5 w-3.5 mr-2" />Edit status & billing</DropdownMenuItem>
                      <DropdownMenuItem onClick={() => createPaymentLink(sub)}><Link2 className="h-3.5 w-3.5 mr-2" />Razorpay payment link</DropdownMenuItem>
                      <DropdownMenuItem onClick={() => viewPayments(sub)}><IndianRupee className="h-3.5 w-3.5 mr-2" />Payments</DropdownMenuItem>
                      {!sub.auto_pay && <DropdownMenuItem onClick={() => setPayingSub(sub)}><HandCoins className="h-3.5 w-3.5 mr-2" />Record a payment</DropdownMenuItem>}
                      {!sub.auto_pay && CLOSED_STATUSES.includes(sub.status) && <DropdownMenuItem onClick={() => setGiftingSub(sub)} data-testid={`free-access-${sub.business_slug}`}><Gift className="h-3.5 w-3.5 mr-2" />Give access without payment</DropdownMenuItem>}
                      {(['trial', 'trialing'].includes(sub.status) || (sub.status === 'expired' && sub.trial_end && !sub.auto_pay)) && <DropdownMenuItem onClick={() => setExtendingSub(sub)}><CalendarPlus className="h-3.5 w-3.5 mr-2" />Extend trial</DropdownMenuItem>}
                      {sub.status !== 'active' && !CLOSED_STATUSES.includes(sub.status) && <DropdownMenuItem onClick={() => changeStatus(sub, 'active')}><PlayCircle className="h-3.5 w-3.5 mr-2" />Activate</DropdownMenuItem>}
                      {sub.status === 'active' && <DropdownMenuItem onClick={() => changeStatus(sub, 'suspended')}><PauseCircle className="h-3.5 w-3.5 mr-2" />Suspend</DropdownMenuItem>}
                      {sub.status !== 'cancelled' && <DropdownMenuItem onClick={() => changeStatus(sub, 'cancelled')} className="text-red-600 focus:text-red-600"><XCircle className="h-3.5 w-3.5 mr-2" />Cancel</DropdownMenuItem>}
                    </DropdownMenuContent>
                  </DropdownMenu>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>

      <RecordPaymentDialog sub={payingSub} plans={plans} onClose={() => setPayingSub(null)}
        onSaved={payment => { const sub = payingSub; setPayingSub(null); refresh(); if (billing?.sub?.id === sub.id) viewPayments(sub); printReceiptPrompt(payment, sub.business_name); }} />
      <FreeAccessDialog sub={giftingSub} plans={plans} onClose={() => setGiftingSub(null)} onSaved={() => { setGiftingSub(null); refresh(); }} />
      <ExtendTrialDialog sub={extendingSub} onClose={() => setExtendingSub(null)} onSaved={() => { setExtendingSub(null); refresh(); }} />

      {/* Edit Subscription Sheet */}
      <Dialog open={Boolean(cancelling)} onOpenChange={open => { if (!open) setCancelling(null); }}>
        <DialogContent data-testid="cancel-dialog">
          <DialogHeader>
            <DialogTitle>Cancel {cancelling?.business_name}'s subscription?</DialogTitle>
            <DialogDescription>
              {paidUntil(cancelling)
                ? `They have paid until ${new Date(paidUntil(cancelling)).toLocaleDateString('en-IN')}. Our refund policy promises they keep using Taskoora until then.`
                : 'They have no paid time left, so the subscription ends now.'} Automatic payments stop either way.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter className="gap-2 sm:gap-0">
            <Button variant="outline" onClick={() => setCancelling(null)}>Keep subscription</Button>
            <Button variant="outline" className="text-red-600" onClick={() => cancelSubscription('now')}>{paidUntil(cancelling) ? 'End now' : 'Cancel subscription'}</Button>
            {paidUntil(cancelling) && <Button className="bg-blue-600 hover:bg-blue-700" onClick={() => cancelSubscription('period_end')}>End when paid time runs out</Button>}
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Sheet open={sheetOpen} onOpenChange={setSheetOpen}>
        <SheetContent className="sm:max-w-md">
          <SheetHeader><SheetTitle className="font-heading">Save changes</SheetTitle></SheetHeader>
          <form onSubmit={handleUpdate} className="space-y-5 mt-6">
            <div className="p-3 bg-zinc-50 rounded-md text-sm">
              <span className="text-zinc-500">Business: </span>
              <span className="font-medium text-zinc-900">{editingSub?.business_name}</span>
            </div>
            <div className="space-y-2">
              <Label>Plan</Label>
              {editingSub?.auto_pay && <p className="text-xs text-amber-800" data-testid="auto-pay-note">This customer pays automatically, so the plan and billing period can only change through a payment link. Use "Change plan…" for that.</p>}
              <Select disabled={Boolean(editingSub?.auto_pay)} value={form.plan_id} onValueChange={v => setForm({...form, plan_id: v})}>
                <SelectTrigger data-testid="sub-plan-select"><SelectValue placeholder="Select plan" /></SelectTrigger>
                <SelectContent>
                  {plans.map(p => (
                    <SelectItem key={p.id} value={p.id}>{p.name} — ₹{p.pricing?.monthly}/mo</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-2">
              <Label>Billing</Label>
              <Select disabled={Boolean(editingSub?.auto_pay)} value={form.billing_cycle} onValueChange={v => setForm({...form, billing_cycle: v})}>
                <SelectTrigger data-testid="sub-cycle-select"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="monthly">Monthly</SelectItem>
                  <SelectItem value="yearly">Yearly</SelectItem>
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-2">
              <Label>Status</Label>
              <Select value={form.status} onValueChange={v => setForm({...form, status: v})}>
                <SelectTrigger data-testid="sub-status-select"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {['active', 'trial', 'suspended', 'expired', 'cancelled'].map(s => (
                    <SelectItem key={s} value={s}>{subscriptionStatusLabel(s)}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <Button type="submit" className="w-full bg-blue-600 hover:bg-blue-700" data-testid="sub-submit-btn">Save changes</Button>
          </form>
        </SheetContent>
      </Sheet>
    </div>
  );
}
