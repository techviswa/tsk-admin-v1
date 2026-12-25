// The POS records table with row actions and paging.
import { statusWords } from '@/components/pos-admin/PosAdminFilters';
import { displayValue, recordCurrency } from '@/lib/posOperations';
import { STATUS_CLASSES, formatAmount, formatDate } from '@/lib/posAdminRecords';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Table, TableSkeletonRows, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { Eye, Pencil, Trash2 } from 'lucide-react';

function statusBadge(value) {
  const normalized = String(value || 'unknown').toLowerCase();
  return <Badge className={`text-xs ${STATUS_CLASSES[normalized] || 'bg-zinc-100 text-zinc-600 border-zinc-200'}`}>{statusWords(normalized)}</Badge>;
}

export default function PosAdminTable({ resource, config, data, loading, refreshPending, amountFormat, statuses, posOwned, offset, onPage, onEdit, onDelete, onStatusChange }) {
  return (
    <>
      <div className="bg-white border border-zinc-200 rounded-lg overflow-hidden shadow-sm">
        <Table>
          <TableHeader>
            <TableRow className="bg-zinc-50 hover:bg-zinc-50">
              <TableHead className="text-xs font-semibold uppercase tracking-widest text-zinc-500">{config.primary}</TableHead>
              <TableHead className="text-xs font-semibold uppercase tracking-widest text-zinc-500">Business</TableHead>
              <TableHead className="text-xs font-semibold uppercase tracking-widest text-zinc-500">{config.category}</TableHead>
              <TableHead className="text-xs font-semibold uppercase tracking-widest text-zinc-500">{config.owner}</TableHead>
              <TableHead className="text-xs font-semibold uppercase tracking-widest text-zinc-500">{config.amount}</TableHead>
              <TableHead className="text-xs font-semibold uppercase tracking-widest text-zinc-500">Status</TableHead>
              <TableHead className="text-xs font-semibold uppercase tracking-widest text-zinc-500">Due / Created</TableHead>
              <TableHead className="w-32" />
            </TableRow>
          </TableHeader>
          <TableBody>
            {loading ? (
              <TableSkeletonRows columns={8} />
            ) : data.records.length === 0 ? (
              <TableRow><TableCell colSpan={8} className="text-center py-12 text-zinc-500">{refreshPending ? 'POS refresh is in progress. No saved records match this view yet.' : 'No records match this view.'}</TableCell></TableRow>
            ) : data.records.map(record => (
              <TableRow key={record.id} className="hover:bg-zinc-50/50">
                <TableCell className="py-3">
                  <div>
                    <p className="font-medium text-zinc-900">{resource === 'bills' ? record.invoice_number || record.metadata?.invoice_number || record.metadata?.invoiceNumber || `Bill ${record.pos_external_id || record.id}` : displayValue(record.title)}</p>
                    <p className="text-xs text-zinc-400">{resource === 'bills' && !record.invoice_number && !record.metadata?.invoice_number && !record.metadata?.invoiceNumber ? 'No invoice number recorded in POS' : (record.contact ? displayValue(record.contact) : '—')}</p>
                    {resource === 'sales-orders' && (
                      <p className="text-xs text-zinc-400">
                        {record.order_items?.length || 0} items · Receipt {record.receipt_number || '-'} · Invoice {record.invoice_number || '-'}
                      </p>
                    )}
                    {resource === 'payments' && (
                      <p className="text-xs text-zinc-400">{record.payment_method || record.category || 'manual'} · refund {record.refund_status || 'none'}</p>
                    )}
                    {resource === 'inventory' && record.amount !== null && record.amount !== undefined && record.amount !== '' && Number.isFinite(Number(record.amount)) && Number(record.reorder_level ?? -1) >= 0 && Number(record.amount) <= Number(record.reorder_level) && (
                      <Badge className="mt-1 text-xs bg-amber-100 text-amber-700 border-amber-200">low stock</Badge>
                    )}
                    {resource === 'customers' && (
                      <p className="text-xs text-zinc-400">{record.phone || '-'} · {record.email || '-'} · {record.loyalty_points || 0} points</p>
                    )}
                    {resource === 'tables' && (
                      <p className="text-xs text-zinc-400">{record.dining_area || '-'} · QR {record.table_qr_code || '-'} · {(record.reservations || []).length} reservations</p>
                    )}
                    {resource === 'kitchen-kot' && (
                      <p className="text-xs text-zinc-400">Chef {record.chef_name || '-'} · {(record.ticket_items || []).length} items</p>
                    )}
                    {resource === 'taxes-charges' && (
                      <p className="text-xs text-zinc-400">{record.tax_mode || '-'} · tax {record.tax_rate ?? 0}% · svc {record.service_charge ?? 0}</p>
                    )}
                    {resource === 'discounts-coupons' && (
                      <p className="text-xs text-zinc-400">{record.coupon_code || '-'} · {record.discount_type || '-'} · limit {record.usage_limit ?? '-'}</p>
                    )}
                  </div>
                </TableCell>
                <TableCell className="py-3 text-sm text-zinc-600">{record.business_name}</TableCell>
                <TableCell className="py-3 text-sm text-zinc-600">{record.category ? displayValue(record.category) : '—'}</TableCell>
                <TableCell className="py-3 text-sm text-zinc-600">{record.owner_name ? displayValue(record.owner_name) : '—'}</TableCell>
                <TableCell className="py-3 text-sm text-zinc-600">{displayValue(record.amount, amountFormat, recordCurrency(record))}{resource === 'customers' && record.metadata?.total_spent_by_currency?.length > 1 && record.metadata.total_spent_by_currency.map(row => <p key={row.currency} className="text-xs text-zinc-500">{row.currency}: {formatAmount(row.amount)}</p>)}</TableCell>
                <TableCell className="py-3">
                  <div className="flex flex-col items-start gap-1">
                    {statusBadge(record.status)}
                    {resource === 'tables' && record.table_status && statusBadge(record.table_status)}
                    {resource === 'sales-orders' && record.payment_status && statusBadge(record.payment_status)}
                    {resource === 'payments' && record.refund_status && statusBadge(record.refund_status)}
                  </div>
                </TableCell>
                <TableCell className="py-3 text-sm text-zinc-600">{record.due_date || formatDate(record.created_at)}</TableCell>
                <TableCell className="py-3">
                  <div className="flex items-center justify-end gap-1.5">
                    {!posOwned(record) && <Select value={record.status || ''} onValueChange={status => onStatusChange(record, status)}>
                      <SelectTrigger className="h-8 w-28"><SelectValue /></SelectTrigger>
                      <SelectContent>{statuses.map(status => <SelectItem key={status} value={status}>{statusWords(status)}</SelectItem>)}</SelectContent>
                    </Select>}
                    <Button aria-label={`${posOwned(record) ? 'View' : 'Edit'} ${record.title}`} variant="ghost" size="icon" className="h-8 w-8" onClick={() => onEdit(record)}>{posOwned(record) || resource === 'sales-orders' ? <Eye className="h-3.5 w-3.5" /> : <Pencil className="h-3.5 w-3.5" />}</Button>
                    {!posOwned(record) && <Button aria-label={`Delete ${record.title}`} variant="ghost" size="icon" className="h-8 w-8 text-red-600 hover:text-red-700 hover:bg-red-50" onClick={() => onDelete(record)}><Trash2 className="h-3.5 w-3.5" /></Button>}
                  </div>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>

      {data.records.length > 0 && (
        <div className="flex flex-wrap justify-between items-center gap-3 text-sm text-zinc-500">
          <span>{`${offset + 1}–${offset + data.records.length}`} of {data.pagination?.total ?? data.summary?.total ?? data.records.length}</span>
          {(offset > 0 || data.pagination?.has_more) && <div className="flex gap-2"><Button variant="outline" disabled={loading || offset === 0} onClick={() => onPage(Math.max(0, offset - 50))}>Previous</Button><Button variant="outline" disabled={loading || !data.pagination?.has_more} onClick={() => onPage(offset + 50)}>Next</Button></div>}
        </div>
      )}
    </>
  );
}
