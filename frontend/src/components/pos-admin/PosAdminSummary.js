// Summary boxes above the POS records table. A box only appears when it has something to show.
import { statusWords } from '@/components/pos-admin/PosAdminFilters';
import RecordValueSummary from '@/components/RecordValueSummary';
import { displayValue, mergeRupees } from '@/lib/posOperations';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';

function Box({ title, children }) {
  return <Card className="shadow-sm border-zinc-200"><CardContent className="p-4 sm:p-5"><p className="text-xs font-semibold uppercase tracking-widest text-zinc-400">{title}</p>{children}</CardContent></Card>;
}
const Chips = ({ rows, label, count }) => <div className="flex flex-wrap gap-1.5 mt-2">{rows.map(row => <Badge key={label(row)} variant="outline" className="text-xs">{label(row)}: {count(row)}</Badge>)}</div>;
const money = row => (row.amount == null ? 'Unavailable' : displayValue(row.amount, 'money', row.currency));

export default function PosAdminSummary({ resource, config, data, hasSnapshot, loading, loadError, monetary, paymentReport, kitchenPerformance, reportsSummary, exportReport }) {
  const total = data.summary?.total || 0;
  const statuses = data.summary?.status_counts || [];
  const methods = mergeRupees(paymentReport?.by_method || [], 'method');
  return (
    <>
      {loadError && <p role="alert" className="rounded border border-red-200 bg-red-50 p-3 text-sm text-red-700">Records could not refresh: {loadError}{hasSnapshot ? '. Showing the last loaded records.' : ''}</p>}
      {!hasSnapshot && loading && <p role="status" className="text-sm text-zinc-500">Loading records…</p>}
      {hasSnapshot && total > 0 && (
        <div className="grid grid-cols-2 md:grid-cols-3 gap-3 sm:gap-4">
          <Box title="Records"><p className="text-2xl font-semibold text-zinc-900 mt-1">{displayValue(total, 'quantity')}</p></Box>
          {monetary && <Card className="shadow-sm border-zinc-200"><CardContent className="p-4 sm:p-5"><RecordValueSummary summary={data.summary} label={resource === 'bills' ? 'Invoice totals' : resource === 'payments' ? 'Payments recorded' : config.amount} /></CardContent></Card>}
          {statuses.length > 0 && <Box title="By status"><Chips rows={statuses} label={row => statusWords(row.status)} count={row => row.count} /></Box>}
        </div>
      )}

      {resource === 'payments' && hasSnapshot && total === 0 && <p className="rounded border bg-white p-4 text-sm text-zinc-600">No payments are recorded for this view. Bills are separate from payments received; payments are taken in the POS.</p>}
      {resource === 'payments' && paymentReport && total > 0 && (
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3 sm:gap-4">
          {methods.length > 0 && <Box title="By payment method"><Chips rows={methods} label={row => statusWords(row.method)} count={money} /></Box>}
          {(paymentReport.by_refund || []).filter(row => row.refund_status && row.refund_status !== 'none').length > 0 && <Box title="Refunds"><Chips rows={paymentReport.by_refund.filter(row => row.refund_status && row.refund_status !== 'none')} label={row => statusWords(row.refund_status)} count={row => row.count} /></Box>}
        </div>
      )}

      {resource === 'kitchen-kot' && kitchenPerformance?.total_tickets > 0 && (
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3 sm:gap-4">
          <Box title="Kitchen tickets"><p className="text-2xl font-semibold text-zinc-900 mt-1">{kitchenPerformance.total_tickets}</p></Box>
          {kitchenPerformance.by_status?.length > 0 && <Box title="By status"><Chips rows={kitchenPerformance.by_status} label={row => statusWords(row.status)} count={row => row.count} /></Box>}
          {kitchenPerformance.by_chef?.length > 0 && <Box title="By chef"><Chips rows={kitchenPerformance.by_chef} label={row => row.chef} count={row => row.tickets} /></Box>}
        </div>
      )}

      {resource === 'reports-analytics' && reportsSummary && (
        <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-3 sm:gap-4">
          {Object.entries(reportsSummary).map(([key, value]) => (
            <Card key={key} className="shadow-sm border-zinc-200">
              <CardContent className="p-4 sm:p-5">
                <p className="text-xs font-semibold uppercase tracking-widest text-zinc-400">{statusWords(key)}</p>
                <p className="text-2xl font-semibold text-zinc-900 mt-1">{value.count ?? value.active ?? value.total ?? 0}</p>
                {value.definition && <p className="text-xs text-zinc-500 mt-2">{String(value.definition).replace(/;?\s*selected UTC dates/i, '')}</p>}
                {mergeRupees(value.amount_by_currency || []).map(row => <p key={row.currency} className="text-sm font-medium mt-1">{row.amount == null ? 'Unavailable: some amounts are not valid numbers' : money(row)}</p>)}
                <div className="flex gap-2 mt-3">
                  <Button variant="outline" size="sm" className="h-9 border-zinc-200" onClick={() => exportReport(key, 'csv')}>Excel (CSV)</Button>
                  <Button variant="outline" size="sm" className="h-9 border-zinc-200" onClick={() => exportReport(key, 'pdf')}>PDF</Button>
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      )}
    </>
  );
}
