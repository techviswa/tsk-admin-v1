// Notices and summary cards above the POS records table (totals, payments, kitchen, reports).
import { statusWords } from '@/components/pos-admin/PosAdminFilters';
import RecordValueSummary from '@/components/RecordValueSummary';
import { formatAmount } from '@/lib/posAdminRecords';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';

export default function PosAdminSummary({ resource, config, data, hasSnapshot, loading, loadError, connected, monetary, paymentReport, kitchenPerformance, reportsSummary, exportReport }) {
  return (
    <>
      {loadError && <p role="alert" className="rounded border border-red-200 bg-red-50 p-3 text-sm text-red-700">Records could not refresh: {loadError}{hasSnapshot ? '. Showing the last loaded records.' : ''}</p>}
      {connected && <p className="text-sm text-zinc-500">Make changes in the POS app; this page shows what the POS has sent.</p>}
      {!hasSnapshot && <p role="status" className="text-sm text-zinc-500">{loading ? 'Loading records and totals…' : 'Record totals are unavailable.'}</p>}
      <div className={`${hasSnapshot ? 'grid' : 'hidden'} grid-cols-2 md:grid-cols-3 gap-3 sm:gap-4`}>
        <Card className="shadow-sm border-zinc-200"><CardContent className="p-5"><p className="text-xs font-semibold uppercase tracking-widest text-zinc-400">Total Records</p><p className="text-2xl font-semibold text-zinc-900 mt-1">{data.summary?.total || 0}</p></CardContent></Card>
        <Card className="shadow-sm border-zinc-200"><CardContent className="p-5"><RecordValueSummary summary={data.summary} monetary={monetary} label={resource === 'bills' ? 'Invoice totals' : resource === 'payments' ? 'Recorded payment amounts' : config.amount} pageCount={data.records.length} /></CardContent></Card>
        <Card className="shadow-sm border-zinc-200"><CardContent className="p-5"><p className="text-xs font-semibold uppercase tracking-widest text-zinc-400">Status Mix</p><div className="flex flex-wrap gap-1.5 mt-2">{(data.summary?.status_counts || []).map(row => <Badge key={row.status} variant="outline" className="text-xs">{statusWords(row.status)}: {row.count}</Badge>)}</div></CardContent></Card>
      </div>

      {resource === 'payments' && hasSnapshot && data.summary?.total === 0 && <p className="rounded border bg-white p-4 text-sm text-zinc-600">No payment transactions are recorded for this view. Invoice sales are separate from payments received. Manage payment collection in POS.</p>}
      {resource === 'payments' && paymentReport && data.summary?.total > 0 && (
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          <Card className="shadow-sm border-zinc-200"><CardContent className="p-5"><p className="text-xs font-semibold uppercase tracking-widest text-zinc-400">Payment Method Report</p><div className="flex flex-wrap gap-1.5 mt-2">{paymentReport.by_method?.map(row => <Badge key={`${row.method}:${row.currency}`} variant="outline" className="text-xs">{row.method} ({row.currency}): {row.amount == null ? "Unavailable" : formatAmount(row.amount)}</Badge>)}</div></CardContent></Card>
          <Card className="shadow-sm border-zinc-200"><CardContent className="p-5"><p className="text-xs font-semibold uppercase tracking-widest text-zinc-400">Payment Status</p><div className="flex flex-wrap gap-1.5 mt-2">{paymentReport.by_status?.map(row => <Badge key={row.status} variant="outline" className="text-xs">{statusWords(row.status)}: {row.count}</Badge>)}</div></CardContent></Card>
          <Card className="shadow-sm border-zinc-200"><CardContent className="p-5"><p className="text-xs font-semibold uppercase tracking-widest text-zinc-400">Refund Status</p><div className="flex flex-wrap gap-1.5 mt-2">{paymentReport.by_refund?.map(row => <Badge key={row.refund_status} variant="outline" className="text-xs">{statusWords(row.refund_status)}: {row.count}</Badge>)}</div></CardContent></Card>
        </div>
      )}

      {resource === 'kitchen-kot' && kitchenPerformance && (
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          <Card className="shadow-sm border-zinc-200"><CardContent className="p-5"><p className="text-xs font-semibold uppercase tracking-widest text-zinc-400">Kitchen Tickets</p><p className="text-2xl font-semibold text-zinc-900 mt-1">{kitchenPerformance.total_tickets || 0}</p></CardContent></Card>
          <Card className="shadow-sm border-zinc-200"><CardContent className="p-5"><p className="text-xs font-semibold uppercase tracking-widest text-zinc-400">Ticket Status</p><div className="flex flex-wrap gap-1.5 mt-2">{kitchenPerformance.by_status?.map(row => <Badge key={row.status} variant="outline" className="text-xs">{statusWords(row.status)}: {row.count}</Badge>)}</div></CardContent></Card>
          <Card className="shadow-sm border-zinc-200"><CardContent className="p-5"><p className="text-xs font-semibold uppercase tracking-widest text-zinc-400">Chef Performance</p><div className="flex flex-wrap gap-1.5 mt-2">{kitchenPerformance.by_chef?.map(row => <Badge key={row.chef} variant="outline" className="text-xs">{row.chef}: {row.tickets}</Badge>)}</div></CardContent></Card>
        </div>
      )}

      {resource === 'reports-analytics' && reportsSummary && (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-4">
          {Object.entries(reportsSummary).map(([key, value]) => (
            <Card key={key} className="shadow-sm border-zinc-200">
              <CardContent className="p-5">
                <p className="text-xs font-semibold uppercase tracking-widest text-zinc-400">{statusWords(key)}</p>
                <p className="text-2xl font-semibold text-zinc-900 mt-1">{value.count ?? value.active ?? value.total ?? 0}</p>
                <p className="text-xs text-zinc-500 mt-2">{value.definition}</p>
                {value.amount_by_currency?.map(row => <p key={row.currency} className="text-sm mt-1">{row.currency}: {row.amount == null ? "Unavailable ? invalid source amounts" : formatAmount(row.amount)}</p>)}
                <div className="flex gap-1.5 mt-3">
                  <Button variant="outline" size="sm" className="h-8 border-zinc-200" onClick={() => exportReport(key, 'csv')}>CSV</Button>
                  <Button variant="outline" size="sm" className="h-8 border-zinc-200" onClick={() => exportReport(key, 'pdf')}>PDF</Button>
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      )}
    </>
  );
}
