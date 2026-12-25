// Search, status, business, outlet and date filters for the POS records table.
// On phones only the search box shows; the rest open with "Filters" so records stay in view.
import { useState } from 'react';
import { readableText } from '@/lib/posOperations';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { SlidersHorizontal } from 'lucide-react';

export const statusWords = (status) => readableText(String(status || '')).replace(/^./, c => c.toUpperCase());

function Field({ label, children }) {
  return <label className="block space-y-1"><span className="block text-xs font-medium text-zinc-500">{label}</span>{children}</label>;
}

export default function PosAdminFilters({ filters, setFilters, statuses, businesses, selectedBusiness, effectiveBusinessId, outletOptions, outletError, onRetryOutlets }) {
  const [open, setOpen] = useState(false);
  const active = [filters.status !== 'all' && filters.status, filters.outlet_id, filters.date_from, filters.date_to, !selectedBusiness && filters.business_id].filter(Boolean).length;
  return (
    <Card className="shadow-sm border-zinc-200">
      {outletError && <p role="alert" className="p-3 text-sm text-amber-800">Outlet choices could not load: {outletError} <Button variant="outline" size="sm" onClick={onRetryOutlets}>Retry outlets</Button></p>}
      <CardContent className="p-3 sm:p-4 space-y-3">
        <div className="flex gap-2 md:hidden">
          <Input aria-label="Search records" placeholder="Search" className="h-10" value={filters.search} onChange={e => setFilters({ ...filters, search: e.target.value })} />
          <Button type="button" variant="outline" className="h-10 shrink-0 gap-1.5" onClick={() => setOpen(value => !value)} aria-expanded={open}>
            <SlidersHorizontal className="h-4 w-4" />Filters{active ? ` (${active})` : ''}
          </Button>
        </div>
        <div className={`${open ? 'grid' : 'hidden'} md:grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-3`}>
          <div className="hidden md:block lg:col-span-2">
            <Field label="Search"><Input placeholder="Name, number or note" value={filters.search} onChange={e => setFilters({ ...filters, search: e.target.value })} /></Field>
          </div>
          <Field label="Status">
            <Select value={filters.status} onValueChange={status => setFilters({ ...filters, status })}>
              <SelectTrigger aria-label="Status"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="all">All statuses</SelectItem>
                {statuses.map(status => <SelectItem key={status} value={status}>{statusWords(status)}</SelectItem>)}
              </SelectContent>
            </Select>
          </Field>
          {!selectedBusiness && (
            <Field label="Restaurant">
              <Select value={filters.business_id || 'all'} onValueChange={value => setFilters({ ...filters, business_id: value === 'all' ? '' : value, outlet_id: '' })}>
                <SelectTrigger aria-label="Restaurant"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">All restaurants</SelectItem>
                  {(businesses || []).map(biz => <SelectItem key={biz.id} value={biz.id}>{biz.name}</SelectItem>)}
                </SelectContent>
              </Select>
            </Field>
          )}
          <Field label="Outlet">
            <select aria-label="Outlet" className="block h-9 w-full rounded-md border border-zinc-200 bg-white px-2 text-sm text-zinc-900 disabled:opacity-60" disabled={!effectiveBusinessId} value={filters.outlet_id} onChange={e => setFilters({ ...filters, outlet_id: e.target.value })}>
              <option value="">All outlets</option>
              {outletOptions.map(outlet => <option key={outlet.id} value={outlet.id}>{outlet.name}{outlet.status === 'active' ? '' : ` (${outlet.status})`}</option>)}
            </select>
          </Field>
          <Field label="From date"><Input aria-label="From date" type="date" value={filters.date_from} onChange={e => setFilters({ ...filters, date_from: e.target.value })} /></Field>
          <Field label="To date"><Input aria-label="To date" type="date" value={filters.date_to} onChange={e => setFilters({ ...filters, date_to: e.target.value })} /></Field>
        </div>
      </CardContent>
    </Card>
  );
}
