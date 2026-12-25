import { useCallback, useEffect, useRef, useState } from 'react';
import api, { formatApiError } from '@/lib/api';
import { toast } from 'sonner';
import { useAuth } from '@/contexts/AuthContext';
import { useBusiness } from '@/components/layout/DashboardLayout';
import { hasPlatformPermission } from '@/lib/permissions';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Card, CardContent } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Textarea } from '@/components/ui/textarea';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { CheckCircle2, AlertTriangle, RefreshCw, SlidersHorizontal, CloudOff } from 'lucide-react';
import { planLabel } from '@/lib/wording';

export const FEATURE_LABELS = {
  billing: 'Billing',
  products: 'Products & menu',
  reports: 'Reports',
  staff: 'Staff',
  'table-management': 'Table management',
  kot: 'Kitchen (KOT)',
  inventory: 'Inventory',
  barcode: 'Barcodes',
  'batch-tracking': 'Batch tracking',
  'outlet-inventory-allocation': 'Outlet stock allocation',
  'outlet-purchase-orders': 'Outlet purchase orders',
  'delivery-route-plan': 'Delivery route plan',
  'qr-studio': 'QR Studio (QR ordering & branding)',
};

export const LIMIT_LABELS = {
  outlets: 'Outlets',
  staff: 'Staff',
  products: 'Products',
  qr_tables: 'QR tables',
  monthly_orders: 'Orders per month',
};

const showLimit = (value) => (value === null || value === 'unlimited' ? 'Unlimited' : value ?? '—');

function ReasonDialog({ request, onCancel, onConfirm }) {
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => { setReason(''); setBusy(false); }, [request]);
  if (!request) return null;
  const submit = async () => {
    setBusy(true);
    try { await onConfirm(reason.trim()); } finally { setBusy(false); }
  };
  return (
    <Dialog open onOpenChange={(open) => { if (!open) onCancel(); }}>
      <DialogContent data-testid="reason-dialog">
        <DialogHeader>
          <DialogTitle>{request.title}</DialogTitle>
          <DialogDescription>{request.description} The reason is saved in the audit log.</DialogDescription>
        </DialogHeader>
        <div className="space-y-2">
          <Label htmlFor="override-reason">Reason</Label>
          <Textarea id="override-reason" value={reason} onChange={(e) => setReason(e.target.value)}
            placeholder="e.g. Agreed with owner on call, ticket #123" />
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={onCancel} disabled={busy}>Cancel</Button>
          <Button onClick={submit} disabled={busy || reason.trim().length < 5} data-testid="reason-confirm">
            {busy ? 'Saving…' : 'Confirm'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function SyncBadge({ control }) {
  if (!control.desired) return <Badge variant="outline" className="text-zinc-600">No active subscription</Badge>;
  if (!control.live?.available) return <Badge className="bg-amber-100 text-amber-800 border-amber-200"><CloudOff className="h-3 w-3 mr-1" />POS not reachable</Badge>;
  if (control.in_sync) return <Badge className="bg-emerald-100 text-emerald-700 border-emerald-200"><CheckCircle2 className="h-3 w-3 mr-1" />POS matches</Badge>;
  return <Badge className="bg-amber-100 text-amber-800 border-amber-200"><AlertTriangle className="h-3 w-3 mr-1" />Waiting for POS to update</Badge>;
}

export default function BusinessControlPage() {
  const { user } = useAuth();
  const { businesses, selectedBusiness, selectBusiness } = useBusiness();
  const canWrite = hasPlatformPermission(user, 'entitlements.write');
  const [businessId, setLocalBusinessId] = useState(selectedBusiness?.id || '');
  // The page and the picker at the top always show the same restaurant.
  const setBusinessId = (id) => { setLocalBusinessId(id); const match = businesses.find(b => b.id === id); if (match && match.id !== selectedBusiness?.id) selectBusiness(match); };
  const [control, setControl] = useState(null);
  const [overrides, setOverrides] = useState({ entitlement_overrides: [], limit_overrides: [] });
  const [catalog, setCatalog] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [reasonRequest, setReasonRequest] = useState(null);
  const [limitDrafts, setLimitDrafts] = useState({});
  const [addonDraft, setAddonDraft] = useState({ addon_id: '', quantity: 1 });
  const [switches, setSwitches] = useState(null);
  const requestId = useRef(0);

  useEffect(() => { if (selectedBusiness?.id) setLocalBusinessId(selectedBusiness.id); }, [selectedBusiness?.id]);

  const load = useCallback(async () => {
    if (!businessId) return;
    const current = ++requestId.current;
    setSwitches(null);
    setLoading(true);
    setError('');
    try {
      const [controlRes, overridesRes] = await Promise.all([
        api.get(`/businesses/${businessId}/pos-control`),
        api.get(`/subscriptions/business/${businessId}/overrides`),
      ]);
      if (current !== requestId.current) return;
      setControl(controlRes.data);
      setOverrides(overridesRes.data);
      // Switches come from the POS itself; a POS that cannot provide them must not break the page.
      api.get(`/businesses/${businessId}/pos-features`)
        .then(({ data }) => { if (current === requestId.current) setSwitches(data); })
        .catch((err) => { if (current === requestId.current) setSwitches({ available: false, reason: formatApiError(err) }); });
    } catch (err) {
      if (current === requestId.current) { setControl(null); setError(formatApiError(err)); }
    } finally {
      if (current === requestId.current) setLoading(false);
    }
  }, [businessId]);

  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    api.get('/subscriptions/addons/catalog').then(({ data }) => setCatalog(data)).catch(() => setCatalog([]));
  }, []);

  const askReason = (title, description, action) => setReasonRequest({ title, description, action });
  const runWithReason = async (reason) => {
    try {
      await reasonRequest.action(reason);
      toast.success('Saved. The POS is updated within about a minute.');
      setReasonRequest(null);
      load();
    } catch (err) { toast.error(formatApiError(err)); }
  };

  const overriddenFeature = (codes) => overrides.entitlement_overrides.filter(row => codes.includes(row.feature_code));
  const featureOverride = (key, enabled) => {
    const codes = control.feature_catalog.find(row => row.key === key)?.admin_codes || [];
    const label = FEATURE_LABELS[key] || key;
    askReason(`${enabled ? 'Turn on' : 'Turn off'} ${label}`,
      `${label} will be ${enabled ? 'on' : 'off'} for this business regardless of its plan.`,
      async (reason) => {
        // Any one code turns a POS feature on; every code must be off to turn it off.
        for (const code of (enabled ? codes.slice(0, 1) : codes)) {
          await api.post('/subscriptions/entitlement-overrides', { business_id: businessId, feature_code: code, enabled, reason });
        }
      });
  };
  const clearFeatureOverride = (key) => {
    const codes = control.feature_catalog.find(row => row.key === key)?.admin_codes || [];
    const rows = overriddenFeature(codes);
    askReason(`Return ${FEATURE_LABELS[key] || key} to the plan`, 'The override is removed and the plan decides again.',
      async (reason) => {
        for (const row of rows) {
          await api.delete(`/subscriptions/business/${businessId}/entitlement-overrides/${encodeURIComponent(row.feature_code)}`, { data: { reason } });
        }
      });
  };
  const saveLimit = (key, code) => {
    const raw = String(limitDrafts[key] ?? '').trim().toLowerCase();
    const value = raw === 'unlimited' ? 'unlimited' : Number(raw);
    if (raw === '' || (value !== 'unlimited' && (!Number.isInteger(value) || value < 0))) {
      toast.error('Enter a whole number, or "unlimited"');
      return;
    }
    askReason(`Set ${LIMIT_LABELS[key] || key} limit to ${raw}`, 'This replaces the plan limit for this business.',
      (reason) => api.post('/subscriptions/limit-overrides', { business_id: businessId, limit_code: code, value, reason }));
  };
  const clearLimit = (key, code) => askReason(`Return ${LIMIT_LABELS[key] || key} to the plan limit`, 'The override is removed.',
    (reason) => api.delete(`/subscriptions/business/${businessId}/limit-overrides/${encodeURIComponent(code)}`, { data: { reason } }));
  const grantAddon = async () => {
    if (!addonDraft.addon_id) { toast.error('Choose an add-on'); return; }
    try {
      await api.post('/subscriptions/addons', { business_id: businessId, addon_id: addonDraft.addon_id, quantity: Number(addonDraft.quantity) || 1 });
      toast.success('Add-on granted. The POS is updated within about a minute.');
      setAddonDraft({ addon_id: '', quantity: 1 });
      load();
    } catch (err) { toast.error(formatApiError(err)); }
  };
  const setAddonStatus = (grant, status) => askReason(`${status === 'cancelled' ? 'Cancel' : 'Reactivate'} ${grant.addon_code}`,
    status === 'cancelled' ? 'The add-on stops applying; its history is kept.' : 'The add-on applies again.',
    (reason) => api.put(`/subscriptions/addons/${grant.id}`, { status, reason }));

  const flipSwitch = (featureKey, enabled, outlet) => {
    const label = FEATURE_LABELS[featureKey] || featureKey;
    const where = outlet ? `at ${outlet.outlet_name || 'this outlet'}` : 'for the whole business';
    const body = outlet ? { outlets: { [outlet.outlet_id]: { [featureKey]: enabled } } } : { business: { [featureKey]: enabled } };
    askReason(`${enabled ? 'Switch on' : 'Switch off'} ${label} ${where}`,
      'The POS applies this immediately; open POS screens refresh.',
      (reason) => api.put(`/businesses/${businessId}/pos-features`, { ...body, reason, expected_version: switches?.version }));
  };

  const liveFeatures = new Set(control?.live?.enabled_features || []);
  const desiredFeatures = new Set(control?.desired?.enabled_features || []);
  const limitOverrideFor = (code) => overrides.limit_overrides.find(row => row.limit_code === code);

  return (
    <div className="space-y-6" data-testid="business-control-page">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h1 className="text-2xl font-heading font-semibold text-zinc-950 tracking-tight">Features & limits</h1>
          <p className="text-sm text-zinc-500 mt-0.5">Choose what each business can use in the POS (features, limits, add-ons) and check the POS has applied it</p>
        </div>
        <div className="flex items-center gap-2">
          <Select value={businessId} onValueChange={setBusinessId}>
            <SelectTrigger className="w-64" data-testid="control-business-select"><SelectValue placeholder="Choose a business" /></SelectTrigger>
            <SelectContent>
              {businesses.map(b => <SelectItem key={b.id} value={b.id}>{b.name}</SelectItem>)}
            </SelectContent>
          </Select>
          <Button variant="outline" size="icon" onClick={load} disabled={!businessId || loading} aria-label="Refresh">
            <RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} />
          </Button>
        </div>
      </div>

      {!businessId && <Card><CardContent className="p-8 text-center text-sm text-zinc-500">Choose a business to see its POS features and limits.</CardContent></Card>}
      {error && <Card className="border-red-200"><CardContent className="p-5 text-sm text-red-700">{error}</CardContent></Card>}

      {control && (
        <>
          <Card className="shadow-sm">
            <CardContent className="p-5 grid gap-4 md:grid-cols-4">
              <div>
                <p className="text-xs text-zinc-500">Plan here</p>
                <p className="text-sm font-medium text-zinc-900">{control.plan?.name || 'No plan'}</p>
                <p className="text-xs text-zinc-500">Subscription: {control.subscription?.status || 'none'}</p>
              </div>
              <div>
                <p className="text-xs text-zinc-500">Plan the POS should run</p>
                <p className="text-sm font-medium text-zinc-900 ">{planLabel(control.desired?.plan)}</p>
              </div>
              <div>
                <p className="text-xs text-zinc-500">Plan the POS reports</p>
                <p className="text-sm font-medium text-zinc-900 capitalize">{control.live?.available ? (control.live.plan_name || control.live.plan || '—') : '—'}</p>
                {!control.live?.available && <p className="text-xs text-amber-700">{control.live?.reason}</p>}
              </div>
              <div className="flex flex-col items-start gap-1">
                <p className="text-xs text-zinc-500">Status</p>
                <SyncBadge control={control} />
                {control.delivery?.status && <p className="text-xs text-zinc-500">Last delivery: {control.delivery.status}{control.delivery.updated_at ? `, ${new Date(control.delivery.updated_at).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' })}` : ''}</p>}
              </div>
            </CardContent>
          </Card>

          <Card className="shadow-sm">
            <CardContent className="p-5">
              <h2 className="text-sm font-semibold text-zinc-900 font-heading mb-3 flex items-center gap-2"><SlidersHorizontal className="h-4 w-4" />POS features</h2>
              <Table>
                <TableHeader><TableRow><TableHead>Feature</TableHead><TableHead>Plan gives</TableHead><TableHead>POS has it</TableHead><TableHead>Override</TableHead>{canWrite && <TableHead className="text-right">Change</TableHead>}</TableRow></TableHeader>
                <TableBody>
                  {control.feature_catalog.map(({ key, admin_codes: codes }) => {
                    const rows = overriddenFeature(codes);
                    const overrideState = rows.length ? (rows.some(r => r.enabled) ? 'Forced on' : 'Forced off') : null;
                    return (
                      <TableRow key={key} data-testid={`feature-row-${key}`}>
                        <TableCell className="text-sm">{FEATURE_LABELS[key] || key}</TableCell>
                        <TableCell>{desiredFeatures.has(key) ? <Badge className="bg-emerald-100 text-emerald-700 border-emerald-200">On</Badge> : <Badge variant="outline">Off</Badge>}</TableCell>
                        <TableCell>{!control.live?.available ? <span className="text-xs text-zinc-400">Unknown</span> : liveFeatures.has(key) ? <Badge className="bg-emerald-100 text-emerald-700 border-emerald-200">On</Badge> : <Badge variant="outline">Off</Badge>}</TableCell>
                        <TableCell className="text-xs">{overrideState ? <span title={rows.map(r => r.reason).join('; ')}>{overrideState}</span> : <span className="text-zinc-400">From plan</span>}</TableCell>
                        {canWrite && (
                          <TableCell className="text-right space-x-1 whitespace-nowrap">
                            <Button size="sm" variant="outline" onClick={() => featureOverride(key, true)}>Force on</Button>
                            <Button size="sm" variant="outline" onClick={() => featureOverride(key, false)}>Force off</Button>
                            {rows.length > 0 && <Button size="sm" variant="ghost" onClick={() => clearFeatureOverride(key)}>Use plan</Button>}
                          </TableCell>
                        )}
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </CardContent>
          </Card>


          <Card className="shadow-sm" data-testid="pos-switches">
            <CardContent className="p-5 space-y-3">
              <div>
                <h2 className="text-sm font-semibold text-zinc-900 font-heading">Switches in the POS</h2>
                <p className="text-xs text-zinc-500">Turn features the plan includes on or off for the whole business or a single outlet. To give a feature the plan does not include, use "Force on" above.</p>
              </div>
              {!switches ? <p className="text-sm text-zinc-500">Loading…</p> : !switches.available ? (
                <p className="text-sm text-amber-800 bg-amber-50 border border-amber-200 rounded-md px-3 py-2" data-testid="pos-switches-unavailable">
                  {switches.code === 'POS_FEATURE_CONTROL_UNSUPPORTED'
                    ? 'Not available yet: this POS version cannot take switch changes from here.'
                    : `The POS did not provide its switches: ${switches.reason || 'unknown error'}`}
                </p>
              ) : (
                <>
                  {switches.outlet_toggles_enforced === false && (switches.outlets || []).length > 0 && (
                    <p className="text-xs text-amber-700">Outlet switches are saved, but this POS version still applies only the business switch.</p>
                  )}
                  <div className="overflow-x-auto">
                    <Table>
                      <TableHeader><TableRow>
                        <TableHead>Feature</TableHead><TableHead>Whole business</TableHead>
                        {(switches.outlets || []).map(o => <TableHead key={o.outlet_id}>{o.outlet_name || o.outlet_id}</TableHead>)}
                      </TableRow></TableHeader>
                      <TableBody>
                        {(switches.business || []).map(row => {
                          const blockedOn = !row.enabled && !row.allowed;
                          return (
                            <TableRow key={row.feature_key} data-testid={`switch-row-${row.feature_key}`}>
                              <TableCell className="text-sm">{FEATURE_LABELS[row.feature_key] || (switches.registry || []).find(r => r.key === row.feature_key)?.label || row.feature_key}</TableCell>
                              <TableCell className="whitespace-nowrap">
                                {row.enabled ? <Badge className="bg-emerald-100 text-emerald-700 border-emerald-200">On</Badge> : <Badge variant="outline">Off</Badge>}
                                {!row.allowed && <span className="ml-2 text-xs text-zinc-400">not in plan</span>}
                                {canWrite && !blockedOn && <Button size="sm" variant="ghost" className="ml-1" onClick={() => flipSwitch(row.feature_key, !row.enabled)}>{row.enabled ? 'Switch off' : 'Switch on'}</Button>}
                              </TableCell>
                              {(switches.outlets || []).map(outlet => {
                                const cell = (outlet.features || []).find(f => f.feature_key === row.feature_key) || { enabled: true, effective: row.enabled };
                                return (
                                  <TableCell key={outlet.outlet_id} className="whitespace-nowrap">
                                    {cell.effective ? <Badge className="bg-emerald-100 text-emerald-700 border-emerald-200">On</Badge> : <Badge variant="outline">Off</Badge>}
                                    {canWrite && row.enabled && <Button size="sm" variant="ghost" className="ml-1" onClick={() => flipSwitch(row.feature_key, !cell.enabled, outlet)}>{cell.enabled ? 'Switch off' : 'Switch on'}</Button>}
                                  </TableCell>
                                );
                              })}
                            </TableRow>
                          );
                        })}
                      </TableBody>
                    </Table>
                  </div>
                </>
              )}
            </CardContent>
          </Card>

          <Card className="shadow-sm">
            <CardContent className="p-5">
              <h2 className="text-sm font-semibold text-zinc-900 font-heading mb-3">Limits and usage</h2>
              <Table>
                <TableHeader><TableRow><TableHead>Limit</TableHead><TableHead>Plan gives</TableHead><TableHead>POS enforces</TableHead><TableHead>Used</TableHead>{canWrite && <TableHead className="text-right">Override</TableHead>}</TableRow></TableHeader>
                <TableBody>
                  {control.limit_catalog.map(({ key, admin_code: code }) => {
                    const override = limitOverrideFor(code);
                    return (
                      <TableRow key={key}>
                        <TableCell className="text-sm">{LIMIT_LABELS[key] || key}{override && <span className="ml-2 text-xs text-blue-700" title={override.reason}>(override)</span>}</TableCell>
                        <TableCell className="text-sm">{control.desired ? showLimit(control.desired.limits?.[key]) : '—'}</TableCell>
                        <TableCell className="text-sm">{control.live?.available ? showLimit(control.live.limits?.[key]) : '—'}</TableCell>
                        <TableCell className="text-sm">{control.live?.available ? (control.live.usage?.[key] ?? '—') : '—'}</TableCell>
                        {canWrite && (
                          <TableCell className="text-right whitespace-nowrap">
                            <div className="inline-flex items-center gap-1">
                              <Input className="h-8 w-28" placeholder="number / unlimited" value={limitDrafts[key] ?? ''}
                                onChange={(e) => setLimitDrafts(d => ({ ...d, [key]: e.target.value }))} aria-label={`${LIMIT_LABELS[key] || key} override`} />
                              <Button size="sm" variant="outline" onClick={() => saveLimit(key, code)}>Set</Button>
                              {override && <Button size="sm" variant="ghost" onClick={() => clearLimit(key, code)}>Use plan</Button>}
                            </div>
                          </TableCell>
                        )}
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </CardContent>
          </Card>

          <Card className="shadow-sm">
            <CardContent className="p-5 space-y-4">
              <h2 className="text-sm font-semibold text-zinc-900 font-heading">Add-ons</h2>
              {control.addons.length === 0 ? <p className="text-sm text-zinc-500">No add-ons granted.</p> : (
                <Table>
                  <TableHeader><TableRow><TableHead>Add-on</TableHead><TableHead>Quantity</TableHead><TableHead>Status</TableHead><TableHead>Granted</TableHead>{canWrite && <TableHead className="text-right">Change</TableHead>}</TableRow></TableHeader>
                  <TableBody>
                    {control.addons.map(grant => (
                      <TableRow key={grant.id}>
                        <TableCell className="text-sm">{catalog.find(a => a.id === grant.addon_id)?.name || grant.addon_code}</TableCell>
                        <TableCell className="text-sm">{grant.quantity}</TableCell>
                        <TableCell><Badge variant="outline" className="capitalize">{grant.status}</Badge></TableCell>
                        <TableCell className="text-xs">{grant.created_at ? new Date(grant.created_at).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' }) : '—'}</TableCell>
                        {canWrite && (
                          <TableCell className="text-right">
                            {grant.status === 'active'
                              ? <Button size="sm" variant="outline" onClick={() => setAddonStatus(grant, 'cancelled')}>Cancel</Button>
                              : <Button size="sm" variant="outline" onClick={() => setAddonStatus(grant, 'active')}>Reactivate</Button>}
                          </TableCell>
                        )}
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
              {canWrite && (
                <div className="flex flex-wrap items-end gap-2">
                  <div className="space-y-1">
                    <Label>Grant an add-on</Label>
                    <Select value={addonDraft.addon_id} onValueChange={(v) => setAddonDraft(d => ({ ...d, addon_id: v }))}>
                      <SelectTrigger className="w-64"><SelectValue placeholder="Choose an add-on" /></SelectTrigger>
                      <SelectContent>
                        {catalog.filter(a => a.status !== 'inactive').map(a => (
                          <SelectItem key={a.id} value={a.id}>{a.name}{a.pricing?.monthly ? ` — ₹${a.pricing.monthly}/month` : ''}</SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="space-y-1">
                    <Label htmlFor="addon-qty">Quantity</Label>
                    <Input id="addon-qty" type="number" min={1} className="w-24" value={addonDraft.quantity}
                      onChange={(e) => setAddonDraft(d => ({ ...d, quantity: e.target.value }))} />
                  </div>
                  <Button onClick={grantAddon}>Grant</Button>
                </div>
              )}
            </CardContent>
          </Card>
        </>
      )}

      <ReasonDialog request={reasonRequest} onCancel={() => setReasonRequest(null)} onConfirm={runWithReason} />
    </div>
  );
}
