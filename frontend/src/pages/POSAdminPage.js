// One POS area (orders, stock, customers…) as a list: a read-only copy once the POS is linked.
// Area settings and record conversion live in lib/posAdminRecords.js; the pieces of the screen in
// components/pos-admin/.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { useBusiness } from '@/components/layout/DashboardLayout';
import api, { formatApiError } from '@/lib/api';
import { displayValue } from '@/lib/posOperations';
import { EMPTY_FORM, MONETARY_RESOURCES, RESOURCE_CONFIG, formToPayload, recordToForm } from '@/lib/posAdminRecords';
import usePosAdminReport from '@/hooks/usePosAdminReport';
import PosAdminSummary from '@/components/pos-admin/PosAdminSummary';
import PosAdminFilters from '@/components/pos-admin/PosAdminFilters';
import PosAdminTable from '@/components/pos-admin/PosAdminTable';
import PosAdminRecordSheet from '@/components/pos-admin/PosAdminRecordSheet';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Plus, RefreshCw } from 'lucide-react';

export default function POSAdminPage() {
  const { resource = 'sales-orders' } = useParams();
  const config = RESOURCE_CONFIG[resource] || RESOURCE_CONFIG['sales-orders'];
  const Icon = config.icon;
  const monetary = MONETARY_RESOURCES.includes(resource);
  const amountFormat = monetary ? 'money' : resource === 'inventory' ? 'quantity' : undefined;
  const { businesses, selectedBusiness } = useBusiness();
  const [snapshot, setSnapshot] = useState(null);
  const [failure, setFailure] = useState(null);
  const [loading, setLoading] = useState(true);
  const [sheetOpen, setSheetOpen] = useState(false);
  const [editing, setEditing] = useState(null);
  const [form, setForm] = useState(EMPTY_FORM);
  const [filters, setFilters] = useState({ search: '', status: 'all', business_id: '', outlet_id: '', date_from: '', date_to: '' });
  const [inventoryMovements, setInventoryMovements] = useState([]);
  const [customerHistory, setCustomerHistory] = useState(null);
  const [historyLimit, setHistoryLimit] = useState(8);
  const [outletOptions, setOutletOptions] = useState([]);
  const [outletError, setOutletError] = useState('');
  const [outletLookupVersion, setOutletLookupVersion] = useState(0);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [paging, setPaging] = useState({ scope: '', offset: 0 });

  const effectiveBusinessId = selectedBusiness?.id || filters.business_id || '';
  const context = `${resource}:${effectiveBusinessId}`;
  const filterScope = JSON.stringify([context, filters.search, filters.status, filters.outlet_id, filters.date_from, filters.date_to]);
  const offset = paging.scope === filterScope ? paging.offset : 0;
  const scope = JSON.stringify([filterScope, offset]);
  const data = snapshot?.scope === scope ? snapshot.value : { records: [], statuses: [], summary: {} };
  const hasSnapshot = snapshot?.scope === scope;
  const loadError = failure?.scope === scope ? failure.message : '';
  const switchedOff = failure?.scope === scope && ['MODULE_DISABLED', 'FEATURE_NOT_INCLUDED'].includes(failure.code);
  const connected = Boolean(businesses.find(business => business.id === effectiveBusinessId)?.pos_external_id);
  const posOwned = record => connected || record?.pos_synced || Boolean(record?.pos_external_id);
  const requestVersion = useRef(0);
  const detailVersion = useRef(0);
  useEffect(() => {
    let cancelled = false;
    setOutletError('');
    setOutletOptions([]); setHistoryLimit(8);
    if (effectiveBusinessId && selectedBusiness?.pos_connection_state !== 'setup_required') (async () => {
      const rows = [];
      while (!cancelled) {
        const { data, headers } = await api.get(`/outlets/business/${effectiveBusinessId}`, { params: { status: 'all', limit: 500, offset: rows.length } });
        rows.push(...data);
        if (data.length < 500 || rows.length >= Number(headers?.['x-total-count'] || Infinity)) break;
      }
      if (!cancelled) setOutletOptions(rows);
    })().catch(error => { if (!cancelled) setOutletError(formatApiError(error)); });
    return () => { cancelled = true; };
  }, [effectiveBusinessId, selectedBusiness?.pos_connection_state, outletLookupVersion]);

  const fetchRecords = useCallback(async () => {
    const version = ++requestVersion.current;
    setLoading(true);
    setFailure(null);
    try {
      const params = {
        limit: 50, offset,
        search: filters.search || undefined,
        status: filters.status !== 'all' ? filters.status : undefined,
        business_id: effectiveBusinessId || undefined,
        outlet_id: filters.outlet_id || undefined,
        date_from: filters.date_from || undefined,
        date_to: filters.date_to || undefined,
      };
      const { data: result } = await api.get(`/pos-admin/${resource}`, { params });
      if (version === requestVersion.current) setSnapshot({ scope, value: result });
    } catch (err) {
      if (version === requestVersion.current) {
        const code = err?.response?.data?.detail?.code;
        setFailure({ scope, code, message: formatApiError(err) });
        // A switched-off module is shown on the page itself; a popup on top would say the same thing twice.
        if (code !== 'MODULE_DISABLED' && code !== 'FEATURE_NOT_INCLUDED') toast.error(formatApiError(err));
      }
    } finally {
      if (version === requestVersion.current) setLoading(false);
    }
  }, [effectiveBusinessId, filters.date_from, filters.date_to, filters.outlet_id, filters.search, filters.status, resource, scope, offset]);

  useEffect(() => { detailVersion.current += 1; setSheetOpen(false); setEditing(null); setCustomerHistory(null); setHistoryLoading(false); }, [context]);

  useEffect(() => {
    fetchRecords();
    return () => { requestVersion.current += 1; };
  }, [fetchRecords]);
  const refreshPending = ['pending', 'running', 'retrying'].includes(data?.refresh_job?.status);
  useEffect(() => {
    if (!refreshPending) return undefined;
    const timer = setInterval(fetchRecords, 10000);
    return () => clearInterval(timer);
  }, [fetchRecords, refreshPending]);

  const reportFilters = { business_id: effectiveBusinessId, outlet_id: filters.outlet_id, date_from: filters.date_from, date_to: filters.date_to };
  const paymentReport = usePosAdminReport(resource === 'payments', '/pos-admin/payments/report', reportFilters, scope);
  const kitchenPerformance = usePosAdminReport(resource === 'kitchen-kot', '/pos-admin/kitchen-kot/performance', reportFilters, scope);
  const reportsSummary = usePosAdminReport(resource === 'reports-analytics', '/pos-admin/reports-analytics/summary', reportFilters, scope);

  const statuses = useMemo(() => data.statuses || [], [data.statuses]);

  const openCreate = () => {
    detailVersion.current += 1;
    setCustomerHistory(null); setHistoryLimit(8);
    setEditing(null);
    setInventoryMovements([]);
    setForm({
      ...EMPTY_FORM,
      business_id: selectedBusiness?.id || '',
      status: statuses[0] || 'active',
      payment_status: resource === 'sales-orders' ? 'pending' : '',
      refund_status: resource === 'payments' ? 'none' : '',
      payment_method: resource === 'payments' ? 'cash' : '',
      movement_type: resource === 'inventory' ? 'stock_in' : '',
      table_status: resource === 'tables' ? 'available' : '',
      chef_name: '',
      report_type: resource === 'reports-analytics' ? 'sales' : '',
      tax_mode: resource === 'taxes-charges' ? 'exclusive' : '',
      discount_type: resource === 'discounts-coupons' ? 'percentage' : '',
      applies_to: resource === 'discounts-coupons' ? 'item' : '',
    });
    setSheetOpen(true);
  };

  const openEdit = async (record) => {
    const detailRequest = ++detailVersion.current;
    setCustomerHistory(null); setHistoryLimit(8); setHistoryLoading(false);
    setEditing(record);
    setForm(recordToForm(record, statuses));
    if (resource === 'inventory') {
      try {
        const { data: result } = await api.get(`/pos-admin/inventory/${record.id}/movements`);
        if (detailRequest !== detailVersion.current) return;
        setInventoryMovements(result);
      } catch {
        if (detailRequest !== detailVersion.current) return;
        setInventoryMovements([]);
      }
    } else {
      setInventoryMovements([]);
    }
    if (resource === 'customers') {
      try {
        const { data: result } = await api.get(`/pos-admin/customers/${record.id}/order-history`);
        if (detailRequest !== detailVersion.current) return;
        setCustomerHistory(result);
      } catch {
        if (detailRequest !== detailVersion.current) return;
        setCustomerHistory(null);
      }
    } else {
      setCustomerHistory(null);
    }
    if (detailRequest === detailVersion.current) setSheetOpen(true);
  };

  const showMoreHistory = async () => {
    const loaded = (customerHistory?.orders || []).length + (customerHistory?.saved_history || []).length;
    if (historyLimit < loaded) { setHistoryLimit(value => value + 20); return; }
    if (!editing || !customerHistory?.pagination?.has_more || historyLoading) return;
    const detailRequest = detailVersion.current;
    setHistoryLoading(true);
    try {
      const { data: result } = await api.get(`/pos-admin/customers/${editing.id}/order-history`, { params: { limit: 50, offset: customerHistory.orders.length } });
      if (detailRequest !== detailVersion.current) return;
      setCustomerHistory(current => ({ ...current, orders: [...current.orders, ...result.orders], pagination: result.pagination }));
      setHistoryLimit(value => value + 20);
    } catch (error) { if (detailRequest === detailVersion.current) toast.error(formatApiError(error)); }
    finally { if (detailRequest === detailVersion.current) setHistoryLoading(false); }
  };

  const saveRecord = async (event) => {
    event.preventDefault();
    const { payload, error } = formToPayload(form);
    if (error) {
      toast.error(error);
      return;
    }
    try {
      if (editing) {
        await api.put(`/pos-admin/${resource}/${editing.id}`, payload);
        toast.success(`${config.title} record updated`);
      } else {
        await api.post(`/pos-admin/${resource}`, payload);
        toast.success(`${config.title} record created`);
      }
      setSheetOpen(false);
      fetchRecords();
    } catch (err) {
      toast.error(formatApiError(err));
    }
  };

  const exportReport = async (reportType, format) => {
    try {
      const params = { report_type: reportType, format, outlet_id: filters.outlet_id || undefined, date_from: filters.date_from || undefined, date_to: filters.date_to || undefined };
      if (effectiveBusinessId) params.business_id = effectiveBusinessId;
      const response = await api.get('/pos-admin/reports-analytics/export', { params, responseType: 'blob' });
      const url = URL.createObjectURL(response.data);
      const link = document.createElement('a');
      link.href = url;
      link.download = `${reportType}-report.${format}`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (err) {
      if (err.response?.data instanceof Blob) {
        try { err.response.data = JSON.parse(await err.response.data.text()); }
        catch { /* Keep the original error if the server returned no JSON detail. */ }
      }
      toast.error(formatApiError(err));
    }
  };

  const deleteRecord = async (record) => {
    if (!window.confirm(`Delete "${record.title}"?`)) return;
    try {
      await api.delete(`/pos-admin/${resource}/${record.id}`);
      toast.success('Record deleted');
      fetchRecords();
    } catch (err) {
      toast.error(formatApiError(err));
    }
  };

  const updateStatus = async (record, status) => {
    try {
      await api.put(`/pos-admin/${resource}/${record.id}`, { status });
      toast.success('Status updated');
      fetchRecords();
    } catch (err) {
      toast.error(formatApiError(err));
    }
  };

  return (
    <div className="space-y-6" data-testid={`pos-admin-${resource}`}>
      <div className="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
        <div>
          <div className="flex items-center gap-2">
            <Icon className="h-6 w-6 text-blue-600" />
            <h1 className="text-2xl font-heading font-semibold text-zinc-950 tracking-tight">{config.title}</h1>
          </div>
          <p className="text-sm text-zinc-500 mt-1">
            {selectedBusiness ? `${selectedBusiness.name} · a read-only copy from the POS` : 'All restaurants · a read-only copy from the POS'}
          </p>
          {data?.refresh_job && data.refresh_job.status !== 'synced' && (
            <p className="mt-1 text-xs text-amber-700">
              POS refresh: {data.refresh_job.status}
              {data.refresh_job.status === 'retrying' && data.refresh_job.run_after
                ? `; next attempt ${new Date(data.refresh_job.run_after).toLocaleString()}` : ''}
            </p>
          )}
          {data?.refresh_job?.status === 'synced' && data.refresh_job.finished_at && <p className="mt-1 text-xs text-zinc-500">Last confirmed POS refresh: {displayValue(data.refresh_job.finished_at, 'date')}</p>}
        </div>
        <div className="flex items-center gap-2">
          <Button variant="outline" size="sm" onClick={fetchRecords} disabled={loading} className="gap-1.5">
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />Refresh
          </Button>
          {!connected && <Button onClick={openCreate} className="gap-1.5 bg-blue-600 hover:bg-blue-700">
            <Plus className="h-3.5 w-3.5" />New Record
          </Button>}
        </div>
      </div>


      {switchedOff ? (
        <div className="rounded-lg border border-zinc-200 bg-white p-6 sm:p-8 text-center space-y-3 shadow-sm" data-testid="module-off">
          <p className="text-base font-medium text-zinc-900">{config.title} is not available for {selectedBusiness?.name || 'this restaurant'}</p>
          <p className="text-sm text-zinc-600 max-w-md mx-auto">{loadError}</p>
          {failure.code === 'MODULE_DISABLED'
            ? <Button asChild className="bg-blue-600 hover:bg-blue-700"><Link to="/modules">Open Modules</Link></Button>
            : <Button asChild className="bg-blue-600 hover:bg-blue-700"><Link to="/change-plan">Change the plan</Link></Button>}
        </div>
      ) : (<>
      <PosAdminSummary resource={resource} config={config} data={data} hasSnapshot={hasSnapshot} loading={loading} loadError={loadError}
        connected={connected} monetary={monetary} paymentReport={paymentReport} kitchenPerformance={kitchenPerformance}
        reportsSummary={reportsSummary} exportReport={exportReport} />

      <PosAdminFilters filters={filters} setFilters={setFilters} statuses={statuses} businesses={businesses} selectedBusiness={selectedBusiness}
        effectiveBusinessId={effectiveBusinessId} outletOptions={outletOptions} outletError={outletError}
        onRetryOutlets={() => setOutletLookupVersion(value => value + 1)} />

      <PosAdminTable resource={resource} config={config} data={data} loading={loading} refreshPending={refreshPending} amountFormat={amountFormat}
        statuses={statuses} posOwned={posOwned} offset={offset} onPage={next => setPaging({ scope: filterScope, offset: next })}
        onEdit={openEdit} onDelete={deleteRecord} onStatusChange={updateStatus} />
      </>)}

      <PosAdminRecordSheet open={sheetOpen} onOpenChange={open => { if (!open) detailVersion.current += 1; setSheetOpen(open); }}
        resource={resource} config={config} editing={editing} posOwned={posOwned} amountFormat={amountFormat} form={form} setForm={setForm}
        statuses={statuses} businesses={businesses} outletOptions={outletOptions} inventoryMovements={inventoryMovements}
        customerHistory={customerHistory} historyLimit={historyLimit} historyLoading={historyLoading} onShowMoreHistory={showMoreHistory}
        onSubmit={saveRecord} />
    </div>
  );
}
