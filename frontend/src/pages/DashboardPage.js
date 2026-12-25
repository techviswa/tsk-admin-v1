import { planLabel } from '@/lib/wording';
import { useState, useEffect } from 'react';
import { Link } from 'react-router-dom';
import { useBusiness } from '@/components/layout/DashboardLayout';
import api, { formatApiError } from '@/lib/api';
import { entityLabel } from '@/lib/posOperations';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import {
  Building2, MapPin, Users, Activity, Package, ReceiptText, IndianRupee, Boxes, Table2, ChefHat,
  AlertTriangle, CheckCircle2, ArrowRight, SlidersHorizontal, Plug, CreditCard, Plus, TrendingUp,
} from 'lucide-react';

const PLATFORM_STAT_CONFIG = [
  { key: 'total_businesses', label: 'Businesses', icon: Building2, color: 'text-blue-600 bg-blue-50', link: '/businesses' },
  { key: 'total_outlets', label: 'Active outlets', icon: MapPin, color: 'text-emerald-600 bg-emerald-50', link: '/outlets' },
  { key: 'total_users', label: 'People with access', icon: Users, color: 'text-amber-600 bg-amber-50', link: '/users' },
];

const BUSINESS_STAT_CONFIG = [
  { key: 'total_revenue', label: 'Sales after refunds', icon: IndianRupee, color: 'text-emerald-600 bg-emerald-50', currency: true, link: '/pos-admin/reports-analytics' },
  { key: 'total_orders', label: 'Orders', icon: ReceiptText, color: 'text-blue-600 bg-blue-50', link: '/pos-admin/sales-orders' },
  { key: 'total_products', label: 'Menu items', icon: Package, color: 'text-violet-600 bg-violet-50', link: '/products' },
  { key: 'total_inventory_items', label: 'Stock items', icon: Boxes, color: 'text-amber-600 bg-amber-50', link: '/pos-admin/inventory' },
];

const SEVERITY = {
  high: { dot: 'bg-red-500', text: 'Urgent' },
  medium: { dot: 'bg-amber-500', text: 'Soon' },
  low: { dot: 'bg-zinc-400', text: 'FYI' },
};

const ACTION_WORDS = {
  created: 'created', updated: 'updated', deleted: 'deleted', status_changed: 'changed the status of',
  sync_failed: 'could not refresh', pos_features_changed: 'changed POS switches for', ran: 'ran',
  login: 'signed in to', logout: 'signed out of',
};

export const activitySentence = (log) => {
  const who = log.user_email === 'system@taskoora' || !log.user_email ? 'Taskoora (automatic)' : log.user_email;
  const verb = ACTION_WORDS[log.action] || String(log.action || 'changed').replace(/_/g, ' ');
  return { who, verb, what: entityLabel(log.entity_type) };
};

export const formatStatValue = (value, config) => {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) return '—';
  const number = Number(value);
  if (config.currency) {
    try {
      // Taskoora restaurants bill in rupees: a missing currency means INR.
      const code = config.currencyCode && config.currencyCode !== 'unspecified' ? config.currencyCode : 'INR';
      return new Intl.NumberFormat('en-IN', { style: 'currency', currency: code, minimumFractionDigits: number % 1 ? 2 : 0, maximumFractionDigits: 2 }).format(number);
    } catch {
      return new Intl.NumberFormat('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(number);
    }
  }
  return new Intl.NumberFormat('en-IN').format(number);
};

const greeting = () => {
  const hour = new Date().getHours();
  return hour < 12 ? 'Good morning' : hour < 17 ? 'Good afternoon' : 'Good evening';
};

function StatCard({ config, value, footer }) {
  const { label, icon: Icon, color, link } = config;
  const body = (
    <CardContent className="p-4 sm:p-5">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="text-xs font-medium text-zinc-500">{label}</p>
          <p className="text-xl sm:text-2xl lg:text-3xl font-semibold text-zinc-900 mt-1 font-heading break-words">{value}</p>
          {footer}
        </div>
        <div className={`hidden sm:flex w-10 h-10 rounded-lg items-center justify-center shrink-0 ${color}`}><Icon className="h-5 w-5" /></div>
      </div>
    </CardContent>
  );
  return (
    <Card className="shadow-sm border-zinc-200 transition-shadow hover:shadow-md">
      {link ? <Link to={link} className="block rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500/40">{body}</Link> : body}
    </Card>
  );
}

function AttentionCard({ attention }) {
  if (!attention) return null;
  const items = attention.items || [];
  return (
    <Card className="shadow-sm border-zinc-200" data-testid="attention-card">
      <CardHeader className="px-6 py-4 border-b border-zinc-100">
        <CardTitle className="text-base font-medium text-zinc-900 flex items-center gap-2">
          {items.length ? <AlertTriangle className="h-4 w-4 text-amber-500" /> : <CheckCircle2 className="h-4 w-4 text-emerald-500" />}
          {items.length ? `Needs attention (${items.length})` : 'Needs attention'}
        </CardTitle>
      </CardHeader>
      <CardContent className="p-0">
        {items.length === 0 ? (
          <div className="px-6 py-10 text-center">
            <CheckCircle2 className="h-8 w-8 text-emerald-500 mx-auto" />
            <p className="mt-2 text-sm font-medium text-zinc-800">All clear</p>
            <p className="text-sm text-zinc-500">No overdue payments, ending trials or POS problems right now.</p>
          </div>
        ) : (
          <ul className="divide-y divide-zinc-100">
            {items.slice(0, 8).map((item, i) => (
              <li key={i} className="px-6 py-3 flex items-center gap-3">
                <span className={`w-2 h-2 rounded-full shrink-0 ${SEVERITY[item.severity]?.dot || 'bg-zinc-400'}`} title={SEVERITY[item.severity]?.text} />
                <div className="flex-1 min-w-0">
                  <p className="text-sm text-zinc-900"><span className="font-medium">{item.business_name}</span> · {item.title}</p>
                  <p className="text-xs text-zinc-500">{item.detail}</p>
                </div>
                <Button asChild size="sm" variant="outline" className="shrink-0"><Link to={item.link}>Open<ArrowRight className="h-3.5 w-3.5 ml-1" /></Link></Button>
              </li>
            ))}
          </ul>
        )}
        {items.length > 8 && <p className="px-6 py-2 text-xs text-zinc-500 border-t border-zinc-100">And {items.length - 8} more.</p>}
      </CardContent>
    </Card>
  );
}

function SalesTrend({ businessId }) {
  const [trend, setTrend] = useState(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let cancelled = false;
    setTrend(null); setFailed(false);
    api.get('/dashboard/sales-trend', { params: { business_id: businessId, days: 14 } })
      .then(({ data }) => { if (!cancelled) setTrend(data); })
      .catch(() => { if (!cancelled) setFailed(true); });
    return () => { cancelled = true; };
  }, [businessId]);
  if (failed) return null;
  if (!trend) return <div className="h-72 bg-zinc-200/70 rounded-lg animate-pulse" />;
  const days = Array.isArray(trend.days) ? trend.days : [];
  if (!days.length) return null;
  const currency = trend.currency && trend.currency !== 'mixed' && trend.currency !== 'unspecified' ? trend.currency : null;
  const money = (value) => formatStatValue(value, { currency: true, currencyCode: currency });
  const total = days.reduce((sum, day) => sum + (day.amount || 0), 0);
  const bills = days.reduce((sum, day) => sum + (day.bills || 0), 0);
  const label = (iso) => new Date(`${iso}T00:00:00`).toLocaleDateString('en-IN', { day: 'numeric', month: 'short' });
  return (
    <Card className="shadow-sm border-zinc-200" data-testid="sales-trend">
      <CardHeader className="px-6 py-4 border-b border-zinc-100 flex flex-row items-center justify-between gap-4 space-y-0">
        <CardTitle className="text-base font-medium text-zinc-900 flex items-center gap-2"><TrendingUp className="h-4 w-4 text-emerald-600" />Sales, last 14 days</CardTitle>
        {trend.currency !== 'mixed' && <div className="text-right"><p className="text-lg font-semibold text-zinc-900">{money(total)}</p><p className="text-xs text-zinc-500">{bills} bills · avg {money(bills ? total / bills : 0)} per bill</p></div>}
      </CardHeader>
      <CardContent className="p-4">
        {trend.currency === 'mixed' ? (
          <p className="text-sm text-zinc-500 py-8 text-center">Bills are in more than one currency, so they are not added together. See Sales reports.</p>
        ) : bills === 0 ? (
          <p className="text-sm text-zinc-500 py-8 text-center">No bills in the last 14 days. New sales appear here after the POS sends them.</p>
        ) : (
          <div className="h-60">
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={days} margin={{ top: 8, right: 8, bottom: 0, left: 0 }}>
                <defs>
                  <linearGradient id="salesFill" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="#10b981" stopOpacity={0.25} />
                    <stop offset="100%" stopColor="#10b981" stopOpacity={0} />
                  </linearGradient>
                </defs>
                <CartesianGrid strokeDasharray="3 3" stroke="#e4e4e7" vertical={false} />
                <XAxis dataKey="date" tickFormatter={label} tick={{ fontSize: 11, fill: '#71717a' }} axisLine={false} tickLine={false} interval="preserveStartEnd" />
                <YAxis tickFormatter={(v) => new Intl.NumberFormat('en-IN', { notation: 'compact' }).format(v)} tick={{ fontSize: 11, fill: '#71717a' }} axisLine={false} tickLine={false} width={44} />
                <Tooltip formatter={(value, _name, item) => [`${money(value)} · ${item.payload.bills} bills`, 'Sales']} labelFormatter={label} />
                <Area type="monotone" dataKey="amount" stroke="#059669" strokeWidth={2} fill="url(#salesFill)" />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        )}
        <p className="text-xs text-zinc-400 mt-2">{trend.definition}</p>
      </CardContent>
    </Card>
  );
}

const QUICK_ACTIONS = [
  { label: 'Add a restaurant', icon: Plus, to: '/new-business' },
  { label: 'Change a plan', icon: CreditCard, to: '/change-plan' },
  { label: 'Features & limits', icon: SlidersHorizontal, to: '/business-control' },
  { label: 'POS check-up', icon: Plug, to: '/pos-checkup' },
];

export default function DashboardPage() {
  const { selectedBusiness } = useBusiness();
  const businessId = selectedBusiness?.id;
  const [snapshot, setSnapshot] = useState(null);
  const stats = snapshot && snapshot.businessId === businessId ? snapshot.data : null;
  const refreshedAt = snapshot && snapshot.businessId === businessId ? snapshot.refreshedAt : null;
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [reload, setReload] = useState(0);
  const [attention, setAttention] = useState(null);

  useEffect(() => {
    let cancelled = false, running = false;
    const fetchStats = async () => {
      if (running) return;
      running = true;
      setLoading(true);
      setError('');
      try {
        const params = businessId ? { business_id: businessId } : {};
        const { data } = await api.get('/dashboard/stats', { params });
        if (!cancelled) setSnapshot({ businessId, data, refreshedAt: new Date().toISOString() });
      } catch (err) {
        console.error('Failed to fetch stats', err);
        if (!cancelled) {
          setError(formatApiError(err));
          setSnapshot(current => current && current.businessId === businessId ? current : { businessId, data: {}, refreshedAt: null });
        }
      } finally {
        running = false;
        if (!cancelled) setLoading(false);
      }
    };
    fetchStats();
    const timer = window.setInterval(() => { if (document.visibilityState !== 'hidden') fetchStats(); }, 30000);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [businessId, reload]);

  useEffect(() => {
    // Only Taskoora staff get this list; anyone else is refused and simply does not see the card.
    let cancelled = false;
    setAttention(null);
    if (businessId) return undefined;
    api.get('/dashboard/attention').then(({ data }) => { if (!cancelled && data && Array.isArray(data.items)) setAttention(data); }).catch(() => {});
    return () => { cancelled = true; };
  }, [businessId, reload]);

  if (!stats && (loading || snapshot?.businessId !== businessId)) {
    return (
      <div className="space-y-4" role="status" aria-label="Loading overview">
        <div className="h-10 w-64 bg-zinc-200 rounded animate-pulse" />
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
          {[1, 2, 3, 4].map(i => <div key={i} className="h-28 bg-zinc-200 rounded-lg animate-pulse" />)}
        </div>
      </div>
    );
  }

  if (!stats) return null;
  const statConfig = selectedBusiness ? BUSINESS_STAT_CONFIG : PLATFORM_STAT_CONFIG;
  const subs = attention?.subscriptions_by_status || null;
  const currencyCode = stats.revenue_by_currency?.[0]?.currency;

  return (
    <div className="space-y-6" data-testid="dashboard-page">
      {error && (
        <div className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700" role="alert">
          Overview could not refresh: {error}
          {refreshedAt && <span> Showing the last confirmed overview from {new Date(refreshedAt).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' })}.</span>}
          <button className="ml-3 underline" onClick={() => setReload(value => value + 1)}>Retry overview</button>
        </div>
      )}

      <div className="flex flex-col gap-1">
        <p className="text-sm text-zinc-500">{greeting()} · {new Date().toLocaleDateString('en-IN', { weekday: 'long', day: 'numeric', month: 'long' })}</p>
        <h1 className="text-3xl tracking-tight font-semibold text-zinc-950 font-heading">{selectedBusiness ? selectedBusiness.name : 'Platform Overview'}</h1>
        <p className="text-sm text-zinc-500">
          {selectedBusiness
            ? `${selectedBusiness.plan ? `${planLabel(selectedBusiness.plan)} plan` : 'No plan'} · ${selectedBusiness.pos_connection_state === 'setup_required' ? 'POS connection needs review' : selectedBusiness.pos_external_id ? 'Connected to the POS' : 'Not connected to a POS'}`
            : 'Everything happening across Taskoora today'}
        </p>
      </div>

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 sm:gap-4">
        {statConfig.map(config => (
          <StatCard key={config.key} config={config}
            value={formatStatValue(stats[config.key], { ...config, currencyCode })}
            footer={config.currency && <p className="text-xs text-zinc-500 mt-1">All time · <span title={stats.revenue_definition}>how it's counted</span></p>} />
        ))}
        {!selectedBusiness && subs && (
          <StatCard config={{ label: 'Paying / on trial', icon: CreditCard, color: 'text-violet-600 bg-violet-50', link: '/subscriptions' }}
            value={`${(subs.active || 0) + (subs.renewal || 0)} / ${(subs.trial || 0) + (subs.trialing || 0)}`}
            footer={(subs.past_due || 0) > 0 ? <p className="text-xs text-red-600 mt-1">{subs.past_due} overdue</p> : <p className="text-xs text-zinc-500 mt-1">No overdue payments</p>} />
        )}
      </div>

      {selectedBusiness ? (
        <div className="grid gap-6 lg:grid-cols-3">
          <div className="lg:col-span-2"><SalesTrend businessId={businessId} /></div>
          <Card className="shadow-sm border-zinc-200">
            <CardHeader className="px-6 py-4 border-b border-zinc-100"><CardTitle className="text-base font-medium text-zinc-900">At a glance</CardTitle></CardHeader>
            <CardContent className="p-0 divide-y divide-zinc-100">
              {[
                { key: 'total_outlets', label: 'Active outlets', icon: MapPin, link: '/outlets' },
                { key: 'total_tables', label: 'Tables', icon: Table2, link: '/pos-admin/tables' },
                { key: 'total_staff_records', label: 'Staff', icon: Users, link: '/pos-admin/staff-shifts' },
                { key: 'total_kitchen_tickets', label: 'Kitchen tickets', icon: ChefHat, link: '/pos-admin/kitchen-kot' },
              ].map(({ key, label, icon: Icon, link }) => (
                <Link key={key} to={link} className="px-6 py-3 flex items-center gap-3 text-sm hover:bg-zinc-50">
                  <Icon className="h-4 w-4 text-zinc-400" /><span className="flex-1 text-zinc-700">{label}</span>
                  <span className="font-semibold text-zinc-900">{formatStatValue(stats[key], {})}</span>
                </Link>
              ))}
            </CardContent>
          </Card>
        </div>
      ) : (
        <div className="grid gap-6 lg:grid-cols-3">
          <div className="lg:col-span-2"><AttentionCard attention={attention} /></div>
          {attention && (
            <Card className="shadow-sm border-zinc-200">
              <CardHeader className="px-6 py-4 border-b border-zinc-100"><CardTitle className="text-base font-medium text-zinc-900">Quick actions</CardTitle></CardHeader>
              <CardContent className="p-2">
                {QUICK_ACTIONS.map(({ label, icon: Icon, to }) => (
                  <Link key={to} to={to} className="flex items-center gap-3 rounded-md px-4 py-2.5 text-sm text-zinc-700 hover:bg-zinc-50">
                    <Icon className="h-4 w-4 text-blue-600" /><span className="flex-1">{label}</span><ArrowRight className="h-3.5 w-3.5 text-zinc-400" />
                  </Link>
                ))}
              </CardContent>
            </Card>
          )}
        </div>
      )}

      <Card className="shadow-sm border-zinc-200">
        <CardHeader className="px-6 py-4 border-b border-zinc-100 flex flex-row items-center justify-between space-y-0">
          <CardTitle className="text-base font-medium text-zinc-900 flex items-center gap-2"><Activity className="h-4 w-4 text-zinc-500" />Recent activity</CardTitle>
          <Link to="/audit-logs" className="inline-flex min-h-[36px] items-center px-2 text-sm text-blue-600 hover:underline">See all</Link>
        </CardHeader>
        <CardContent className="p-0">
          {stats.recent_activity?.length > 0 ? (
            <div className="divide-y divide-zinc-100">
              {stats.recent_activity.map((log, i) => {
                const { who, verb, what } = activitySentence(log);
                return (
                  <div key={i} className="px-6 py-3 flex items-center gap-3 text-sm">
                    <div className={`w-2 h-2 rounded-full shrink-0 ${log.action === 'created' ? 'bg-emerald-500' : log.action === 'deleted' ? 'bg-red-500' : String(log.action).includes('fail') ? 'bg-amber-500' : 'bg-blue-500'}`} />
                    <span className="text-zinc-600 flex-1 min-w-0 truncate"><span className="font-medium text-zinc-800">{who}</span> {verb} <span className="font-medium text-zinc-700">{what}</span></span>
                    <span className="text-xs text-zinc-400 whitespace-nowrap shrink-0">{new Date(log.created_at).toLocaleString('en-IN', { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' })}</span>
                  </div>
                );
              })}
            </div>
          ) : (
            <div className="px-6 py-12 text-center text-sm text-zinc-500">{error ? 'Recent activity could not be loaded.' : 'Nothing has happened yet. Changes made here and in the POS appear in this list.'}</div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
