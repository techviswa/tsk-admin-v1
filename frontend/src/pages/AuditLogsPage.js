import { readableText } from '@/lib/posOperations';
import { useState, useEffect, useCallback } from 'react';
import { useBusiness } from '@/components/layout/DashboardLayout';
import { useAuth } from '@/contexts/AuthContext';
import { hasPlatformPermission } from '@/lib/permissions';
import { actionLabel, describeChanges } from '@/lib/wording';
import { entityLabel } from '@/lib/posOperations';
import api, { formatApiError } from '@/lib/api';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Table, TableSkeletonRows, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Activity, ChevronLeft, ChevronRight } from 'lucide-react';

const ACTION_COLORS = {
  created: 'bg-emerald-100 text-emerald-700 border-emerald-200',
  updated: 'bg-blue-100 text-blue-700 border-blue-200',
  deleted: 'bg-red-100 text-red-700 border-red-200',
  toggled: 'bg-violet-100 text-violet-700 border-violet-200',
  login: 'bg-amber-100 text-amber-700 border-amber-200',
  disabled: 'bg-zinc-100 text-zinc-700 border-zinc-200',
};

export default function AuditLogsPage() {
  const { selectedBusiness } = useBusiness();
  const { user } = useAuth();
  const canReadAll = hasPlatformPermission(user, 'audit.read');
  const [logs, setLogs] = useState([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [page, setPage] = useState(0);
  const [entityFilter, setEntityFilter] = useState('all');
  const [error, setError] = useState('');
  const limit = 20;

  const fetchLogs = useCallback(async (signal) => {
    setError('');
    try {
      let url, params;
      if (selectedBusiness) {
        url = `/audit-logs/business/${selectedBusiness.id}`;
        params = { limit, skip: page * limit };
      } else if (canReadAll) {
        url = '/audit-logs';
        params = { limit, skip: page * limit };
      } else {
        setLoading(false);
        return;
      }
      params.entity_type = entityFilter === 'all' ? undefined : entityFilter;
      const { data } = await api.get(url, { params, signal });
      if (signal?.aborted) return;
      setLogs(data.logs || []);
      setTotal(data.total || 0);
    } catch (err) { if (!signal?.aborted) setError(formatApiError(err)); }
    finally { if (!signal?.aborted) setLoading(false); }
  }, [selectedBusiness, canReadAll, page, entityFilter]);

  useEffect(() => { setPage(0); }, [selectedBusiness, entityFilter]);
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    fetchLogs(controller.signal);
    return () => controller.abort();
  }, [fetchLogs]);

  const totalPages = Math.ceil(total / limit);
  const entities = ['all', 'business', 'outlet', 'module', 'user', 'setting', 'feature_flag', 'integration', 'auth'];

  return (
    <div className="space-y-6" data-testid="audit-logs-page">
      <div className="flex items-center justify-between flex-wrap gap-4">
        <div>
          <h1 className="text-2xl font-heading font-semibold text-zinc-950 tracking-tight">Activity log</h1>
          <p className="text-sm text-zinc-500 mt-0.5">
            {selectedBusiness ? `Who changed what for ${selectedBusiness.name}, newest first` : 'Who changed what across Taskoora, newest first'}
          </p>
        </div>
        <Select value={entityFilter} onValueChange={setEntityFilter}>
          <SelectTrigger className="w-44" data-testid="audit-entity-filter"><SelectValue placeholder="Filter by entity" /></SelectTrigger>
          <SelectContent>
            {entities.map(e => <SelectItem key={e} value={e} className="capitalize">{e === 'all' ? 'All Entities' : e.replace(/_/g, ' ')}</SelectItem>)}
          </SelectContent>
        </Select>
      </div>

      <div className="bg-white border border-zinc-200 rounded-lg overflow-hidden shadow-sm">
        {error && <div role="alert" className="p-3 text-sm text-red-700">Audit logs could not load: {error} <Button variant="outline" size="sm" onClick={() => fetchLogs()}>Retry</Button></div>}
        <Table>
          <TableHeader>
            <TableRow className="bg-zinc-50 hover:bg-zinc-50">
              <TableHead className="text-xs font-semibold uppercase tracking-widest text-zinc-500">When</TableHead>
              <TableHead className="text-xs font-semibold uppercase tracking-widest text-zinc-500">Who</TableHead>
              <TableHead className="text-xs font-semibold uppercase tracking-widest text-zinc-500">What</TableHead>
              <TableHead className="text-xs font-semibold uppercase tracking-widest text-zinc-500">On</TableHead>
              <TableHead className="text-xs font-semibold uppercase tracking-widest text-zinc-500">Changes</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {loading ? (
              <TableSkeletonRows columns={5} />
            ) : error ? null : logs.length === 0 ? (
              <TableRow><TableCell colSpan={5} className="text-center py-12 text-zinc-400">Nothing recorded yet</TableCell></TableRow>
            ) : logs.map(log => (
              <TableRow key={log.id} className="hover:bg-zinc-50/50">
                <TableCell className="text-xs text-zinc-500 py-3 whitespace-nowrap">{new Date(log.created_at).toLocaleString('en-IN', { day: 'numeric', month: 'short', year: 'numeric', hour: 'numeric', minute: '2-digit' })}</TableCell>
                <TableCell className="text-sm text-zinc-700 py-3">{!log.user_email || log.user_email === 'system@taskoora' ? 'Taskoora (automatic)' : log.user_email}</TableCell>
                <TableCell className="py-3"><Badge className={`text-xs ${ACTION_COLORS[log.action] || 'bg-zinc-100 text-zinc-600'}`}>{log.action === 'toggled' && log.details && 'enabled' in log.details ? (log.details.enabled ? 'Switched on' : 'Switched off') : actionLabel(log.action)}</Badge></TableCell>
                <TableCell className="py-3"><Badge variant="outline" className="text-xs">{entityLabel(log.entity_type)}{log.entity_type === 'module' && log.entity_id ? `: ${readableText(log.entity_id)}` : ''}</Badge></TableCell>
                <TableCell className="text-xs text-zinc-500 py-3 max-w-[320px]">
                  {log.details && Object.keys(log.details).length > 0 ? <div className="space-y-0.5">{describeChanges(log.details).map((line, i) => <p key={i} className="text-zinc-700 break-words">{line}</p>)}<details><summary className="cursor-pointer text-zinc-400">Technical details</summary><pre className="mt-2 max-h-48 overflow-auto whitespace-pre-wrap break-words">{JSON.stringify(log.details, null, 2)}</pre></details></div> : '—'}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>

        {totalPages > 1 && (
          <div className="flex items-center justify-between px-4 py-3 border-t border-zinc-200">
            <span className="text-xs text-zinc-500">Page {page + 1} of {totalPages} ({total} changes)</span>
            <div className="flex items-center gap-1">
              <Button variant="outline" size="sm" onClick={() => setPage(p => Math.max(0, p - 1))} disabled={page === 0} className="h-9 w-9 p-0" data-testid="audit-prev-btn"><ChevronLeft className="h-4 w-4" /></Button>
              <Button variant="outline" size="sm" onClick={() => setPage(p => p + 1)} disabled={page >= totalPages - 1} className="h-9 w-9 p-0" data-testid="audit-next-btn"><ChevronRight className="h-4 w-4" /></Button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
