import { useCallback, useEffect, useState } from 'react';
import api, { formatApiError } from '@/lib/api';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Card, CardContent } from '@/components/ui/card';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { CheckCircle2, AlertTriangle, RefreshCw } from 'lucide-react';
import BackupsEmailCard from '@/components/BackupsEmailCard';
import UptimeCard from '@/components/UptimeCard';

export const QUEUE_LABELS = {
  pos_change_jobs: 'POS sync jobs',
  pos_profile_jobs: 'Staff profile updates',
  pos_product_jobs: 'Product changes',
  pos_outlet_jobs: 'Outlet changes',
  pos_provisioning_jobs: 'New business setup',
};

const BRIDGE_CHECKS = {
  product_commands: 'Product changes',
  outlet_commands: 'Outlet changes',
  privacy_erasures: 'Privacy erasures',
  frozen_exports: 'Consistent exports',
};

function Status({ ok, okText = 'Healthy', badText = 'Needs attention' }) {
  return ok
    ? <Badge className="bg-emerald-100 text-emerald-700 border-emerald-200"><CheckCircle2 className="h-3 w-3 mr-1" />{okText}</Badge>
    : <Badge className="bg-red-100 text-red-700 border-red-200"><AlertTriangle className="h-3 w-3 mr-1" />{badText}</Badge>;
}

export default function SystemHealthPage() {
  const [health, setHealth] = useState(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const { data } = await api.get('/operations/health');
      setHealth(data);
    } catch (err) {
      // HTTP 503 carries the full report: it means "unhealthy", not "unavailable".
      if (err?.response?.status === 503 && err.response.data?.queues) setHealth(err.response.data);
      else { setHealth(null); setError(formatApiError(err)); }
    } finally { setLoading(false); }
  }, []);

  useEffect(() => { load(); }, [load]);

  const capabilities = health?.bridge?.capabilities || {};

  return (
    <div className="space-y-6" data-testid="system-health-page">
      <div className="flex items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-heading font-semibold text-zinc-950 tracking-tight">System health</h1>
          <p className="text-sm text-zinc-500 mt-0.5">Is everything running? Background jobs, the POS connection and the database</p>
        </div>
        <Button variant="outline" onClick={load} disabled={loading}><RefreshCw className={`h-4 w-4 mr-2 ${loading ? 'animate-spin' : ''}`} />Check again</Button>
      </div>

      <BackupsEmailCard />
      <UptimeCard />

      {error && <Card className="border-red-200"><CardContent className="p-5 text-sm text-red-700">{error}</CardContent></Card>}

      {health && (
        <>
          <Card className="shadow-sm">
            <CardContent className="p-5 flex flex-wrap items-center gap-6">
              <div><p className="text-xs text-zinc-500">Overall</p><Status ok={health.healthy} okText="All systems healthy" /></div>
              <div><p className="text-xs text-zinc-500">POS connection</p><Status ok={health.bridge?.healthy} okText="Connected" badText={health.bridge?.configured ? 'Problem' : 'Not configured'} /></div>
              <div><p className="text-xs text-zinc-500">Database</p><Status ok={health.indexes?.healthy} /></div>
              <p className="text-xs text-zinc-500 ml-auto">Checked {health.checked_at ? new Date(health.checked_at).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' }) : '—'}</p>
            </CardContent>
          </Card>

          <Card className="shadow-sm">
            <CardContent className="p-5">
              <h2 className="text-sm font-semibold text-zinc-900 font-heading mb-1">Background jobs</h2>
              <p className="text-xs text-zinc-500 mb-3">A job counts as stuck when it has not moved for {Math.round((health.stale_after_seconds || 900) / 60)} minutes. Failed jobs are retried from the screen they belong to.</p>
              <Table>
                <TableHeader><TableRow><TableHead>Queue</TableHead><TableHead>Waiting / running</TableHead><TableHead>Done</TableHead><TableHead>Stuck</TableHead><TableHead>Failed</TableHead><TableHead>Status</TableHead></TableRow></TableHeader>
                <TableBody>
                  {Object.entries(health.queues || {}).map(([name, row]) => {
                    const counts = row.counts || {};
                    const active = (counts.pending || 0) + (counts.running || 0) + (counts.retrying || 0);
                    const done = Object.entries(counts).filter(([status]) => !['pending', 'running', 'retrying', 'failed'].includes(status)).reduce((sum, [, n]) => sum + n, 0);
                    return (
                      <TableRow key={name} data-testid={`queue-${name}`}>
                        <TableCell className="text-sm">{QUEUE_LABELS[name] || name}</TableCell>
                        <TableCell className="text-sm">{active}</TableCell>
                        <TableCell className="text-sm">{done}</TableCell>
                        <TableCell className={`text-sm ${row.stale_active ? 'text-red-700 font-medium' : ''}`}>{row.stale_active}</TableCell>
                        <TableCell className={`text-sm ${row.failed ? 'text-red-700 font-medium' : ''}`}>{row.failed}</TableCell>
                        <TableCell><Status ok={!row.stale_active && !row.failed} okText="OK" badText="Check" /></TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </CardContent>
          </Card>

          <Card className="shadow-sm">
            <CardContent className="p-5 space-y-3">
              <h2 className="text-sm font-semibold text-zinc-900 font-heading">POS connection</h2>
              {health.bridge?.error && <p className="text-sm text-red-700">{health.bridge.error}</p>}
              <div className="grid gap-2 sm:grid-cols-2 md:grid-cols-4">
                {Object.entries(BRIDGE_CHECKS).map(([key, label]) => (
                  <div key={key} className="flex items-center justify-between rounded-md border border-zinc-200 px-3 py-2">
                    <span className="text-sm text-zinc-700">{label}</span>
                    <Status ok={capabilities[key] === 1} okText="Supported" badText="Missing" />
                  </div>
                ))}
              </div>
              {health.indexes?.problems?.length > 0 && (
                <div>
                  <p className="text-sm font-medium text-zinc-900">{health.indexes.problems.length} database check{health.indexes.problems.length === 1 ? '' : 's'} need attention</p>
                  <p className="text-sm text-zinc-600">Everything still works, but some lists may load more slowly. Send this to Taskoora support.</p>
                  <details className="mt-1 text-xs text-zinc-500"><summary className="cursor-pointer">Technical details</summary><ul className="list-disc pl-5 mt-1 break-all">{health.indexes.problems.map((p, i) => <li key={i}>{typeof p === 'string' ? p : JSON.stringify(p)}</li>)}</ul></details>
                </div>
              )}
            </CardContent>
          </Card>
        </>
      )}
    </div>
  );
}
