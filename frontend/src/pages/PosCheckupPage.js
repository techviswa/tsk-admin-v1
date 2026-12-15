import { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import api, { formatApiError } from '@/lib/api';
import { toast } from 'sonner';
import { useBusiness } from '@/components/layout/DashboardLayout';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { friendlyError } from '@/pages/POSBridgePage';
import { AlertTriangle, CheckCircle2, Loader2, RefreshCw, Stethoscope, XCircle, MinusCircle } from 'lucide-react';

// Each check answers one question with ok / warn / fail and, when something is wrong, offers the fix.
export function diagnose({ business, connection, control, resources, switches }) {
  const checks = [];
  const linked = Boolean(business?.pos_external_id && business?.pos_tenant_id);

  checks.push(!connection?.configured
    ? { id: 'server', state: 'fail', title: 'AdminCore is connected to a POS', text: 'No POS address is set on the AdminCore server. Taskoora support sets it.', fix: null }
    : { id: 'server', state: 'ok', title: 'AdminCore is connected to a POS', text: 'The POS address is set.' });

  if (business?.pos_connection_state === 'setup_required' || !linked) {
    const status = business?.pos_provisioning_status;
    checks.push({
      id: 'link', state: status === 'pending' ? 'warn' : 'fail', title: 'This business has a POS account',
      text: status === 'pending' ? 'The POS account is still being created. This usually takes under a minute.'
        : status === 'failed' ? `Creating the POS account failed${business?.pos_provisioning_error ? `: ${friendlyError(business.pos_provisioning_error)}` : '.'}`
          : 'This business is not linked to a POS account.',
      fix: { label: 'Open Businesses to link or retry', to: '/businesses' },
    });
    return checks;
  }
  checks.push({ id: 'link', state: 'ok', title: 'This business has a POS account', text: 'Linked to its POS account.' });

  const live = control?.live || {};
  checks.push(live.available
    ? { id: 'reach', state: 'ok', title: 'The POS is answering', text: `It reports the ${live.plan_name || live.plan || 'current'} plan.` }
    : { id: 'reach', state: 'fail', title: 'The POS is answering', text: `${live.reason || 'The POS did not answer'}. If it was asleep or restarting, try again in a minute.`, fix: { label: 'Check again', action: 'recheck' } });

  if (!control?.desired) {
    checks.push({ id: 'plan', state: 'warn', title: 'The POS runs the right plan', text: 'This business has no active subscription, so there is no plan to send.', fix: { label: 'Change a plan', to: '/change-plan' } });
  } else if (control.in_sync) {
    checks.push({ id: 'plan', state: 'ok', title: 'The POS runs the right plan', text: 'Plan, features and limits match AdminCore.' });
  } else if (control.in_sync === false) {
    const failed = control.delivery?.status === 'failed';
    checks.push({ id: 'plan', state: failed ? 'fail' : 'warn', title: 'The POS runs the right plan',
      text: failed ? `The last attempt to send the plan failed${control.delivery?.last_error ? ` (${friendlyError(control.delivery.last_error.message || control.delivery.last_error)})` : ''}. It retries every 15 minutes.` : 'A plan change is on its way to the POS.',
      fix: { label: 'Send the plan now', action: 'resend' } });
  } else {
    checks.push({ id: 'plan', state: 'skip', title: 'The POS runs the right plan', text: 'Cannot compare while the POS is not answering.' });
  }

  const statuses = (resources || []).map(row => row.last_sync?.status || 'never');
  const broken = (resources || []).filter(row => ['failed', 'partial'].includes(row.last_sync?.status));
  const never = statuses.filter(s => s === 'never').length;
  if (broken.length) {
    checks.push({ id: 'areas', state: 'fail', title: 'Every POS area is up to date',
      text: `${broken.length} area${broken.length > 1 ? 's' : ''} could not refresh: ${broken.slice(0, 4).map(r => r.label).join(', ')}${broken.length > 4 ? '…' : ''}.`,
      fix: { label: 'Refresh everything', action: 'syncAll' } });
  } else if (never) {
    checks.push({ id: 'areas', state: 'warn', title: 'Every POS area is up to date', text: `${never} area${never > 1 ? 's have' : ' has'} not been copied yet.`, fix: { label: 'Refresh everything', action: 'syncAll' } });
  } else {
    checks.push({ id: 'areas', state: 'ok', title: 'Every POS area is up to date', text: `${statuses.filter(s => s === 'success').length} areas up to date${statuses.includes('not_provided') ? '; some are not provided by this POS version' : ''}.` });
  }

  checks.push(switches?.available
    ? { id: 'switches', state: 'ok', title: 'Feature switches can be changed from here', text: 'The POS accepts switch changes from AdminCore.' }
    : { id: 'switches', state: 'warn', title: 'Feature switches can be changed from here', text: switches?.code === 'POS_FEATURE_CONTROL_UNSUPPORTED' ? 'This POS version does not accept switch changes from AdminCore yet.' : 'Could not read the POS switches.' });
  return checks;
}

const ICONS = {
  ok: <CheckCircle2 className="h-5 w-5 text-emerald-600" />,
  warn: <AlertTriangle className="h-5 w-5 text-amber-500" />,
  fail: <XCircle className="h-5 w-5 text-red-600" />,
  skip: <MinusCircle className="h-5 w-5 text-zinc-300" />,
};

export default function PosCheckupPage() {
  const { selectedBusiness, businesses, refreshBusinesses } = useBusiness();
  const businessId = selectedBusiness?.id;
  const [checks, setChecks] = useState(null);
  const [running, setRunning] = useState(false);
  const [fixing, setFixing] = useState('');
  const run = useRef(0);

  const check = useCallback(async () => {
    if (!businessId) return;
    const current = ++run.current;
    setRunning(true);
    const get = (url, params) => api.get(url, { params }).then(r => r.data).catch(() => null);
    const [business, connection, control, resources, switches] = await Promise.all([
      get(`/businesses/${businessId}`), get('/pos-bridge/config'), get(`/businesses/${businessId}/pos-control`),
      get('/pos-bridge/resources', { business_id: businessId }), get(`/businesses/${businessId}/pos-features`),
    ]);
    if (current !== run.current) return;
    setChecks(diagnose({ business: business || selectedBusiness, connection, control, resources, switches }));
    setRunning(false);
  }, [businessId, selectedBusiness]);

  useEffect(() => { setChecks(null); check(); }, [check]);

  const fix = async (action) => {
    setFixing(action);
    try {
      if (action === 'resend') { await api.post(`/pos-bridge/entitlements/${businessId}/retry`); toast.success('Sending the plan to the POS. Checking again in a few seconds.'); }
      if (action === 'syncAll') { await api.post('/pos-bridge/sync-all', null, { params: { business_id: businessId } }); toast.success('Refreshing every area. This takes a few minutes.'); }
      refreshBusinesses?.();
      setTimeout(check, action === 'recheck' ? 0 : 5000);
    } catch (err) { toast.error(formatApiError(err)); } finally { setFixing(''); }
  };

  if (!businessId) {
    return (
      <div className="max-w-2xl space-y-4">
        <h1 className="text-2xl font-heading font-semibold text-zinc-950">POS check-up</h1>
        <Card><CardContent className="p-8 text-center text-sm text-zinc-500">Choose a business with the switcher at the top ({businesses.length} available) to check its POS.</CardContent></Card>
      </div>
    );
  }

  const worst = checks?.some(c => c.state === 'fail') ? 'fail' : checks?.some(c => c.state === 'warn') ? 'warn' : 'ok';
  const headline = !checks ? 'Checking…' : worst === 'ok' ? 'Everything is working' : worst === 'warn' ? 'Working, with something to look at' : 'Something needs fixing';

  return (
    <div className="max-w-2xl space-y-6" data-testid="pos-checkup-page">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-heading font-semibold text-zinc-950 tracking-tight flex items-center gap-2"><Stethoscope className="h-6 w-6 text-blue-600" />POS check-up</h1>
          <p className="text-sm text-zinc-500 mt-1">Checks {selectedBusiness.name}'s connection to the POS, step by step, and offers the fix.</p>
        </div>
        <Button variant="outline" onClick={check} disabled={running}><RefreshCw className={`h-4 w-4 mr-1.5 ${running ? 'animate-spin' : ''}`} />Check again</Button>
      </div>

      <Card className={`shadow-sm ${!checks ? '' : worst === 'ok' ? 'border-emerald-200 bg-emerald-50/40' : worst === 'warn' ? 'border-amber-200 bg-amber-50/40' : 'border-red-200 bg-red-50/40'}`}>
        <CardContent className="p-5 flex items-center gap-3">
          {!checks ? <Loader2 className="h-6 w-6 animate-spin text-blue-600" /> : ICONS[worst]}
          <p className="text-lg font-medium text-zinc-900" data-testid="checkup-headline">{headline}</p>
        </CardContent>
      </Card>

      {checks && (
        <Card className="shadow-sm"><CardContent className="p-0 divide-y divide-zinc-100">
          {checks.map(item => (
            <div key={item.id} className="p-5 flex items-start gap-3" data-testid={`check-${item.id}`}>
              {ICONS[item.state]}
              <div className="flex-1 min-w-0">
                <p className="text-sm font-medium text-zinc-900">{item.title}</p>
                <p className="text-sm text-zinc-600">{item.text}</p>
              </div>
              {item.fix && item.state !== 'ok' && (item.fix.to
                ? <Button asChild size="sm" variant="outline"><Link to={item.fix.to}>{item.fix.label}</Link></Button>
                : <Button size="sm" variant="outline" disabled={Boolean(fixing)} onClick={() => (item.fix.action === 'recheck' ? check() : fix(item.fix.action))}>{fixing === item.fix.action ? 'Working…' : item.fix.label}</Button>)}
            </div>
          ))}
        </CardContent></Card>
      )}
      <p className="text-xs text-zinc-500">Need more detail? <Link to="/pos-bridge" className="text-blue-600 hover:underline">POS connection</Link> lists every area, and <Link to="/system-health" className="text-blue-600 hover:underline">System health</Link> shows background jobs.</p>
    </div>
  );
}
