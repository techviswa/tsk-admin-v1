// Search, status, business, outlet and date filters for the POS records table.
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';

export default function PosAdminFilters({ filters, setFilters, statuses, businesses, selectedBusiness, effectiveBusinessId, outletOptions, outletError, onRetryOutlets }) {
  return (
    <>
      <Card className="shadow-sm border-zinc-200">
        {outletError && <p role="alert" className="p-3 text-sm text-amber-800">Outlet choices could not load: {outletError} <Button variant="outline" size="sm" onClick={onRetryOutlets}>Retry outlets</Button></p>}
        <CardContent className="p-4 grid grid-cols-1 md:grid-cols-6 gap-3">
          <Input placeholder="Search records" value={filters.search} onChange={e => setFilters({ ...filters, search: e.target.value })} />
          <Select value={filters.status} onValueChange={status => setFilters({ ...filters, status })}>
            <SelectTrigger><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All statuses</SelectItem>
              {statuses.map(status => <SelectItem key={status} value={status}>{status.replace(/_/g, ' ')}</SelectItem>)}
            </SelectContent>
          </Select>
          {!selectedBusiness && <Select value={filters.business_id || 'all'} onValueChange={value => setFilters({ ...filters, business_id: value === 'all' ? '' : value, outlet_id: '' })}>
            <SelectTrigger><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All businesses</SelectItem>
              {(businesses || []).map(biz => <SelectItem key={biz.id} value={biz.id}>{biz.name}</SelectItem>)}
            </SelectContent>
          </Select>}
          <label className="text-xs text-zinc-500">Outlet<select aria-label="Outlet" className="mt-1 block w-full rounded border p-2 bg-white text-sm text-zinc-900" disabled={!effectiveBusinessId} value={filters.outlet_id} onChange={e => setFilters({ ...filters, outlet_id: e.target.value })}><option value="">All outlets</option>{outletOptions.map(outlet => <option key={outlet.id} value={outlet.id}>{outlet.name}{outlet.status === 'active' ? '' : ` (${outlet.status})`}</option>)}</select></label>
          <label className="text-xs text-zinc-500">From date<Input aria-label="From date" type="date" value={filters.date_from} onChange={e => setFilters({ ...filters, date_from: e.target.value })} /></label>
          <label className="text-xs text-zinc-500">To date<Input aria-label="To date" type="date" value={filters.date_to} onChange={e => setFilters({ ...filters, date_to: e.target.value })} /></label>
        </CardContent>
      </Card>
    </>
  );
}
