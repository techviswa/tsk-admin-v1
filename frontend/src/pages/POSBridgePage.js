import { useCallback, useEffect, useRef, useState } from 'react';
import { useBusiness } from '@/components/layout/DashboardLayout';
import api, { formatApiError } from '@/lib/api';
import { toast } from 'sonner';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Table, TableSkeletonRows, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { ScrollArea } from '@/components/ui/scroll-area';
import { AlertCircle, CheckCircle2, Clock3, DatabaseZap, Eye, Plug, RefreshCw, RotateCw, XCircle } from 'lucide-react';

const MODE_LABELS = {
  core: 'Core model',
  pos_admin: 'POS admin records',
  qr_codes: 'QR codes',
};

const SYNC_STATUS_CLASSES = {
  success: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  partial: 'bg-amber-50 text-amber-700 border-amber-200',
  failed: 'bg-red-50 text-red-700 border-red-200',
  not_provided: 'bg-zinc-50 text-zinc-500 border-zinc-200',
  queued: 'bg-blue-50 text-blue-700 border-blue-200',
  pending: 'bg-blue-50 text-blue-700 border-blue-200',
  running: 'bg-blue-50 text-blue-700 border-blue-200',
  retrying: 'bg-amber-50 text-amber-700 border-amber-200',
};

export const SYNC_STATUS_WORDS = {
  success: 'Up to date', partial: 'Partly updated', failed: "Couldn't refresh", not_provided: 'Not provided by POS',
  queued: 'Waiting', pending: 'Waiting', running: 'Refreshing…', retrying: 'Retrying soon', not_authorized: 'No access',
};

// The raw error stays available in "Technical details"; people first see what it means.
export function friendlyError(text) {
  const value = String(text || '');
  if (/\b(502|503|504)\b|Bad Gateway|Service Unavailable|timed? ?out|ECONNRESET|ConnectionError/i.test(value)) return "The POS didn't answer. It may have been starting up; it is retried automatically.";
  if (/\b401\b|\b403\b|Unauthorized|Forbidden/i.test(value)) return 'The POS refused the connection key. Check the POS connection settings.';
  if (/\b429\b|rate limit/i.test(value)) return 'The POS asked us to slow down; it is retried automatically.';
  if (/\b404\b/.test(value)) return "The POS doesn't have this area.";
  return value.length > 140 ? `${value.slice(0, 140)}…` : value;
}

const POS_BRIDGE_TIMEOUT_MS = 25000;

function formatSyncTime(value) {
  if (!value) return '-';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '-';
  return date.toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' });
}

function errorText(error) {
  if (!error) return '';
  if (typeof error === 'string') return error;
  if (error.reason) return error.reason;
  if (error.message) return error.message;
  if (error.detail) return typeof error.detail === 'object' ? JSON.stringify(error.detail) : String(error.detail);
  return JSON.stringify(error);
}

export default function POSBridgePage() {
  const { selectedBusiness } = useBusiness();
  const setupRequired = selectedBusiness?.pos_connection_state === 'setup_required';
  const activeBusinessId = useRef(selectedBusiness?.id);
  activeBusinessId.current = selectedBusiness?.id;
  const [config, setConfig] = useState(null);
  const [resources, setResources] = useState([]);
  const [loading, setLoading] = useState(true);
  const [syncing, setSyncing] = useState('');
  const [lastResult, setLastResult] = useState(null);
  const [previewing, setPreviewing] = useState('');
  const [previewSnapshot, setLivePreview] = useState(null);
  const livePreview = previewSnapshot?.businessId === selectedBusiness?.id ? previewSnapshot : null;
  const previewVersion = useRef(0);
  const [queuedJobs, setQueuedJobs] = useState([]);
  const [technical, setTechnical] = useState(false);
  const queueActive = queuedJobs.some(job => ['pending', 'retrying', 'running'].includes(job.status));

  const load = useCallback(async (quiet = false) => {
    if (!quiet) setLoading(true);
    try {
      const params = selectedBusiness ? { business_id: selectedBusiness.id } : {};
      const [{ data: bridgeConfig }, { data: bridgeResources }, { data: jobs }] = await Promise.all([
        api.get('/pos-bridge/config'),
        api.get('/pos-bridge/resources', { params }),
        selectedBusiness ? api.get('/pos-bridge/change-jobs', { params: { ...params, snapshots_only: true } }) : Promise.resolve({ data: [] }),
      ]);
      if (activeBusinessId.current !== selectedBusiness?.id) return;
      setConfig(bridgeConfig);
      setResources(bridgeResources);
      const snapshots = jobs.filter(job => job.id.startsWith('pos-snapshot:'));
      setQueuedJobs(snapshots);
      if (snapshots.length) {
        setLastResult({ results: Object.fromEntries(snapshots.map(job => [job.resource, {
          resource: job.resource,
          status: job.status === 'synced' ? 'success' : job.status,
          count: job.result?.count || 0,
          run_after: job.run_after,
          errors: job.last_error ? (Array.isArray(job.last_error) ? job.last_error : [job.last_error]) : [],
          error_count: job.last_error ? 1 : 0,
        }])) });
      }
    } catch (err) {
      if (activeBusinessId.current === selectedBusiness?.id) toast.error(formatApiError(err));
    } finally {
      if (activeBusinessId.current === selectedBusiness?.id) setLoading(false);
    }
  }, [selectedBusiness]);

  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    previewVersion.current += 1;
    setLivePreview(null); setPreviewing(''); setSyncing(''); setResources([]);
    setLastResult(null);
    setQueuedJobs([]);
  }, [selectedBusiness?.id]);
  useEffect(() => {
    if (!queueActive && !config?.retry_after_seconds) return undefined;
    const timer = setInterval(() => load(true), 10000);
    return () => clearInterval(timer);
  }, [load, queueActive, config?.retry_after_seconds]);

  const syncResource = async (resource) => {
    const businessId = selectedBusiness?.id;
    setSyncing(resource);
    try {
      const params = selectedBusiness ? { business_id: selectedBusiness.id } : {};
      const { data } = await api.post(`/pos-bridge/queue/${resource}`, null, { params, timeout: POS_BRIDGE_TIMEOUT_MS });
      if (activeBusinessId.current !== businessId) return;
      setLastResult(data);
      const label = resources.find(row => row.key === resource)?.label || resource;
      if (data.status === 'queued') toast.success(`${label}: refresh started. It usually takes under a minute.`);
      else if (data.status === 'success') toast.success(`${label}: ${data.count || 0} records updated`);
      else toast.error(`${label}: ${data.count || 0} updated, ${data.error_count || 0} could not be read`);
      load();
    } catch (err) {
      if (activeBusinessId.current === businessId) toast.error(formatApiError(err));
    } finally {
      if (activeBusinessId.current === businessId) setSyncing('');
    }
  };

  const syncAll = async () => {
    const businessId = selectedBusiness?.id;
    setSyncing('all');
    setLastResult(null);
    try {
      const params = selectedBusiness ? { business_id: selectedBusiness.id } : {};
      const { data } = await api.post('/pos-bridge/sync-all', null, { params, timeout: POS_BRIDGE_TIMEOUT_MS });
      if (activeBusinessId.current !== businessId) return;
      setLastResult(data);
      if (data.status === 'queued') toast.success('Refreshing every area from the POS. This takes a few minutes; you can leave this page.');
      else if (data.status === 'success') toast.success('Everything is up to date with the POS');
      else toast.error(`Some areas were skipped (${data.skipped_count || 0}). See the list below and try again.`);
      await load();
    } catch (err) {
      if (activeBusinessId.current === businessId) toast.error(formatApiError(err));
    } finally {
      if (activeBusinessId.current === businessId) setSyncing('');
    }
  };

  const viewLiveResource = async (resource) => {
    const version = ++previewVersion.current;
    const businessId = selectedBusiness?.id;
    setPreviewing(resource.key);
    try {
      const params = selectedBusiness ? { business_id: selectedBusiness.id } : {};
      const { data } = await api.get(`/pos-bridge/proxy/${resource.key}`, { params, timeout: POS_BRIDGE_TIMEOUT_MS });
      if (version !== previewVersion.current || activeBusinessId.current !== businessId) return;
      setLivePreview({
        businessId,
        resource,
        rows: data.rows || [],
        raw: data.raw,
      });
    } catch (err) {
      if (version === previewVersion.current && activeBusinessId.current === businessId) toast.error(formatApiError(err));
    } finally {
      if (version === previewVersion.current && activeBusinessId.current === businessId) setPreviewing('');
    }
  };

  const statusOf = resource => resource.last_sync?.status || 'never';
  const RANK = { failed: 0, partial: 1, retrying: 2, never: 3, not_provided: 5 };
  const sortedResources = [...resources].sort((a, b) => (RANK[statusOf(a)] ?? 4) - (RANK[statusOf(b)] ?? 4));
  const summary = {
    total: resources.length,
    ok: resources.filter(r => statusOf(r) === 'success').length,
    problems: resources.filter(r => ['failed', 'partial'].includes(statusOf(r))).length,
    missing: resources.filter(r => statusOf(r) === 'not_provided').length,
  };
  const previewRows = livePreview?.rows || [];
  const previewColumns = Array.from(new Set(previewRows.slice(0, 20).flatMap(row => Object.keys(row || {}))))
    .filter(key => !['passwordHash', 'password_hash'].includes(key))
    .slice(0, 8);
  const lastResultRows = lastResult?.results
    ? Object.entries(lastResult.results).map(([key, value]) => ({ key, ...value }))
    : lastResult
      ? [{ key: lastResult.resource || 'sync', ...lastResult }]
      : [];

  return (
    <div className="space-y-6" data-testid="pos-bridge-page">
      <div className="flex flex-col gap-3 lg:flex-row lg:items-end lg:justify-between">
        <div>
          <div className="flex items-center gap-2">
            <Plug className="h-6 w-6 text-blue-600" />
          <h1 className="text-2xl font-heading font-semibold text-zinc-950 tracking-tight">POS connection</h1>
          </div>
          <p className="text-sm text-zinc-500 mt-1">
            The admin panel keeps a copy of every POS area and refreshes it automatically. Check here that everything is up to date.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button variant="outline" size="sm" onClick={() => load()} disabled={loading} className="gap-1.5">
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />Reload
          </Button>
          <Button variant="outline" size="sm" disabled={setupRequired || !selectedBusiness || Boolean(syncing) || queueActive} onClick={async () => {
            setSyncing('features');
            try {
              await api.post(`/pos-bridge/entitlements/${selectedBusiness.id}/retry`);
              toast.info('Sending the plan and features to the POS again');
              await load(true);
            } catch (error) { toast.error(formatApiError(error)); }
            finally { setSyncing(''); }
          }} title="Send this business's plan, features and limits to the POS again">Resend plan to POS</Button>
          <Button size="sm" onClick={syncAll} disabled={setupRequired || !selectedBusiness || !config?.configured || Boolean(syncing) || queueActive} className="gap-1.5 bg-blue-600 hover:bg-blue-700">
            <RotateCw className={`h-3.5 w-3.5 ${syncing.startsWith('all') ? 'animate-spin' : ''}`} />Refresh everything
          </Button>
        </div>
      </div>

      {config?.retry_after_seconds > 0 && (
        <div role="status" className="rounded-md border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900">
          The POS asked us to slow down. Waiting refreshes continue automatically in about {Math.ceil(config.retry_after_seconds / 60)} minutes. Everything already copied is still available.
        </div>
      )}

      <Card className={`shadow-sm ${config?.configured ? 'border-emerald-200 bg-emerald-50/30' : 'border-amber-200 bg-amber-50/30'}`}>
        <CardContent className="p-5 flex items-start gap-3">
          {config?.configured ? <CheckCircle2 className="h-5 w-5 text-emerald-600 mt-0.5" /> : <AlertCircle className="h-5 w-5 text-amber-600 mt-0.5" />}
          <div className="min-w-0 flex-1">
            <p className={`text-sm font-medium ${config?.configured ? 'text-emerald-900' : 'text-amber-900'}`}>
              {config?.configured ? 'Connected to the POS' : 'Not connected to a POS yet'}
            </p>
            <p className={`text-sm mt-1 break-all ${config?.configured ? 'text-emerald-800' : 'text-amber-800'}`}>
              {config?.configured
                ? (selectedBusiness ? `${summary.ok} of ${summary.total} areas up to date${summary.problems ? `, ${summary.problems} with a problem` : ''}${summary.missing ? `, ${summary.missing} not provided by this POS version` : ''}.` : 'Choose a business at the top to see its areas.')
                : 'Taskoora support connects the POS from the server settings.'}
            </p>
          </div>
          {'api_key_configured' in (config || {}) ? (
            <div className="flex flex-col gap-1">
              <Badge variant="outline" className="text-xs">{config.api_key_configured ? 'Connection key set' : 'No connection key'}</Badge>
            </div>
          ) : null}
        </CardContent>
      </Card>

      <Card className="shadow-sm border-zinc-200">
        <CardHeader className="px-5 py-4 border-b border-zinc-100">
          <CardTitle className="text-base font-medium text-zinc-900 flex items-center gap-2">
            <DatabaseZap className="h-4 w-4 text-zinc-500" />Areas copied from the POS
            <label className="ml-auto flex items-center gap-2 text-xs font-normal text-zinc-500"><input type="checkbox" checked={technical} onChange={e => setTechnical(e.target.checked)} />Technical details</label>
          </CardTitle>
        </CardHeader>
        <CardContent className="p-0">
          <Table>
            <TableHeader>
              <TableRow className="bg-zinc-50 hover:bg-zinc-50">
                <TableHead className="text-xs font-medium text-zinc-500">Area</TableHead>
                {technical && <TableHead className="text-xs font-medium text-zinc-500">POS address</TableHead>}
                {technical && <TableHead className="text-xs font-medium text-zinc-500">Stored in</TableHead>}
                {technical && <TableHead className="text-xs font-medium text-zinc-500">Kind</TableHead>}
                <TableHead className="text-xs font-medium text-zinc-500">Records here</TableHead>
                <TableHead className="text-xs font-medium text-zinc-500">Last updated</TableHead>
                <TableHead className="text-xs font-medium text-zinc-500">Status</TableHead>
                <TableHead className="w-56" />
              </TableRow>
            </TableHeader>
            <TableBody>
              {loading ? (
                <TableSkeletonRows columns={8} />
              ) : resources.length === 0 ? (
                <TableRow><TableCell colSpan={8} className="text-center py-12 text-zinc-500">{selectedBusiness ? 'No POS areas are available for this business.' : 'Choose a business at the top to see what is copied from its POS.'}</TableCell></TableRow>
              ) : sortedResources.map(resource => (
                <TableRow key={resource.key} className="hover:bg-zinc-50/50">
                  <TableCell className="py-3 font-medium text-zinc-900">{resource.label}</TableCell>
                  {technical && <TableCell className="py-3 text-xs font-mono text-zinc-500">/api/{(resource.endpoint_candidates || [resource.endpoint]).join(' | /api/')}</TableCell>}
                  {technical && <TableCell className="py-3 text-xs font-mono text-zinc-500">{resource.collection}</TableCell>}
                  {technical && <TableCell className="py-3"><Badge variant="outline" className="text-xs">{MODE_LABELS[resource.mode] || resource.mode}</Badge></TableCell>}
                  <TableCell className="py-3 text-sm text-zinc-600">{resource.local_count}</TableCell>
                  <TableCell className="py-3 text-sm text-zinc-600">
                    {formatSyncTime(resource.last_sync?.finished_at)}
                    {resource.last_sync?.synced_count !== undefined && (
                      <div className="text-xs text-zinc-400 mt-0.5">
                        {resource.last_sync.synced_count} received{resource.last_sync.error_count ? `, ${resource.last_sync.error_count} unreadable` : ''}
                      </div>
                    )}
                  </TableCell>
                  <TableCell className="py-3">
                    {resource.last_sync ? (
                      <div className="space-y-1">
                        <Badge variant="outline" className={`text-xs ${SYNC_STATUS_CLASSES[resource.last_sync.status] || 'bg-zinc-50 text-zinc-600 border-zinc-200'}`}>
                          {resource.last_sync.status === 'success' && <CheckCircle2 className="h-3 w-3 mr-1" />}
                          {resource.last_sync.status === 'partial' && <AlertCircle className="h-3 w-3 mr-1" />}
                          {resource.last_sync.status === 'failed' && <XCircle className="h-3 w-3 mr-1" />}
                          {SYNC_STATUS_WORDS[resource.last_sync.status] || resource.last_sync.status}
                        </Badge>
                        {(resource.last_sync.errors || []).length > 0 && (
                          <p className="max-w-72 text-xs text-red-600" title={errorText(resource.last_sync.errors[0])}>
                            {friendlyError(errorText(resource.last_sync.errors[0]))}
                          </p>
                        )}
                      </div>
                    ) : (
                      <Badge variant="outline" className="text-xs bg-zinc-50 text-zinc-500 border-zinc-200">
                        <Clock3 className="h-3 w-3 mr-1" />Not refreshed yet
                      </Badge>
                    )}
                  </TableCell>
                  <TableCell className="py-3">
                    <div className="flex justify-end gap-2">
                      <Button
                        variant="outline"
                        size="sm"
                        className="h-8 gap-1.5 border-zinc-200"
                        disabled={setupRequired || !selectedBusiness || !config?.configured || Boolean(previewing) || config?.retry_after_seconds > 0}
                        onClick={() => viewLiveResource(resource)}
                        title="Look at what the POS has right now, without saving it"
                      >
                        <Eye className={`h-3.5 w-3.5 ${previewing === resource.key ? 'animate-pulse' : ''}`} />Preview
                      </Button>
                      <Button
                        variant="outline"
                        size="sm"
                        className="h-8 gap-1.5 border-zinc-200"
                        disabled={setupRequired || !selectedBusiness || !config?.configured || Boolean(syncing) || queueActive}
                        onClick={() => syncResource(resource.key)}
                      >
                        <RotateCw className={`h-3.5 w-3.5 ${syncing === resource.key || syncing === `all:${resource.key}` ? 'animate-spin' : ''}`} />Refresh
                      </Button>
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </CardContent>
      </Card>

      {lastResult && (
        <Card className="shadow-sm border-zinc-200">
          <CardHeader className="px-5 py-4 border-b border-zinc-100">
            <CardTitle className="text-base font-medium text-zinc-900">What just happened</CardTitle>
          </CardHeader>
          <CardContent className="p-5 space-y-4">
            <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
              {lastResultRows.map(row => (
                <div key={row.key} className="rounded-md border border-zinc-200 bg-white p-3">
                  <div className="flex items-center justify-between gap-2">
                    <p className="text-sm font-medium text-zinc-900">{resources.find(resource => resource.key === row.key)?.label || ({ 'tenant-entitlements': 'Plan & features' }[row.key]) || String(row.key).replace(/-/g, ' ').replace(/^./, c => c.toUpperCase())}</p>
                    <Badge variant="outline" className={`text-xs ${SYNC_STATUS_CLASSES[row.status] || 'bg-zinc-50 text-zinc-600 border-zinc-200'}`}>
                      {SYNC_STATUS_WORDS[row.status || (row.error_count ? 'failed' : 'success')] || row.status}
                    </Badge>
                  </div>
                  <div className="mt-2 text-xs text-zinc-500">
                    {['queued', 'pending', 'running', 'retrying'].includes(row.status) ? 'Will update shortly' : `${row.count || 0} received${row.error_count ? `, ${row.error_count} unreadable` : ''}`}
                  </div>
                  {row.status === 'retrying' && <p className="mt-2 text-xs text-amber-700">Next try: {formatSyncTime(row.run_after)}</p>}
                  {(row.errors || []).length > 0 && (
                    <p className="mt-2 text-xs text-red-600 line-clamp-2" title={errorText(row.errors[0])}>
                      {friendlyError(errorText(row.errors[0]))}
                    </p>
                  )}
                </div>
              ))}
            </div>
            <details><summary className="text-sm cursor-pointer text-zinc-500">Technical details (for support)</summary><pre className="mt-2 text-xs whitespace-pre-wrap break-words bg-zinc-50 border border-zinc-200 rounded-md p-3 max-h-72 overflow-auto">
              {JSON.stringify(lastResult, null, 2)}
            </pre></details>
          </CardContent>
        </Card>
      )}

      <Dialog open={Boolean(livePreview)} onOpenChange={open => { if (!open) { previewVersion.current += 1; setLivePreview(null); } }}>
        <DialogContent className="max-w-6xl max-h-[86vh] p-0 overflow-hidden">
          <DialogHeader className="px-5 py-4 border-b border-zinc-100">
            <DialogTitle className="font-heading text-lg">
              What the POS has now: {livePreview?.resource?.label}
            </DialogTitle>
            <p className="text-sm text-zinc-500">
              A look at the POS right now. Nothing is saved; press “Save this here” to update the copy here.
            </p>
          </DialogHeader>
          <div className="px-5 py-3 border-b border-zinc-100 flex items-center justify-between">
            <div className="text-sm text-zinc-600">
              Records: <span className="font-semibold text-zinc-900">{previewRows.length}</span>
            </div>
            {livePreview?.resource && (
              <Button size="sm" className="bg-blue-600 hover:bg-blue-700 gap-1.5" disabled={setupRequired || Boolean(syncing)} onClick={() => syncResource(livePreview.resource.key)}>
                <RotateCw className={`h-3.5 w-3.5 ${syncing === livePreview.resource.key ? 'animate-spin' : ''}`} />Save this here
              </Button>
            )}
          </div>
          <ScrollArea className="max-h-[62vh]">
            {previewRows.length === 0 ? (
              <div className="px-5 py-12 text-center text-sm text-zinc-400">The POS has no records here right now</div>
            ) : (
              <div className="min-w-full overflow-x-auto">
                <Table>
                  <TableHeader>
                    <TableRow className="bg-zinc-50 hover:bg-zinc-50">
                      {previewColumns.map(column => (
                        <TableHead key={column} className="text-xs font-semibold uppercase tracking-widest text-zinc-500 whitespace-nowrap">{column}</TableHead>
                      ))}
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {previewRows.slice(0, 100).map((row, idx) => (
                      <TableRow key={row?.id || row?._id || idx}>
                        {previewColumns.map(column => (
                          <TableCell key={column} className="max-w-64 truncate py-3 text-sm text-zinc-700">
                            {typeof row?.[column] === 'object' ? JSON.stringify(row[column]) : String(row?.[column] ?? '')}
                          </TableCell>
                        ))}
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
                {previewRows.length > 100 && (
                  <div className="px-5 py-3 text-xs text-zinc-500 border-t border-zinc-100">
                    Showing the first 100. Saving copies all of them.
                  </div>
                )}
              </div>
            )}
            <details className="border-t border-zinc-100 p-5">
              <summary className="text-xs text-zinc-500 cursor-pointer mb-2">Technical details (raw POS answer)</summary>
              <pre className="text-xs whitespace-pre-wrap break-words bg-zinc-50 border border-zinc-200 rounded-md p-3">
                {JSON.stringify(livePreview?.raw, null, 2)}
              </pre>
            </details>
          </ScrollArea>
        </DialogContent>
      </Dialog>
    </div>
  );
}
