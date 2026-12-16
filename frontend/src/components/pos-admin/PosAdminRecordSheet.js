// Side panel for one POS record: read-only details for POS-owned records, otherwise the create/edit form.
import { displayValue, recordCurrency } from '@/lib/posOperations';
import { formatAmount, formatDate } from '@/lib/posAdminRecords';
import OperationalRecordDetails from '@/components/OperationalRecordDetails';
import StructuredRecordEditor from '@/components/StructuredRecordEditor';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Sheet, SheetContent, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { Textarea } from '@/components/ui/textarea';

export default function PosAdminRecordSheet({ open, onOpenChange, resource, config, editing, posOwned, amountFormat, form, setForm, statuses, businesses, outletOptions, inventoryMovements, customerHistory, historyLimit, historyLoading, onShowMoreHistory, onSubmit }) {
  return (
    <>
      <Sheet open={open} onOpenChange={onOpenChange}>
        <SheetContent className="sm:max-w-xl overflow-y-auto">
          <SheetHeader><SheetTitle className="font-heading">{editing ? `${posOwned(editing) ? 'View' : 'Edit'} ${config.title}` : `New ${config.title}`}</SheetTitle></SheetHeader>
          {editing && posOwned(editing) ? <div className="space-y-4 mt-6"><p className="text-sm text-zinc-500">This record belongs to POS. Make operational changes there.</p><OperationalRecordDetails record={editing} config={{ columns: [[config.primary, 'title'], [config.category, 'category'], [config.owner, 'owner_name'], [config.contact, 'contact'], [config.amount, 'amount', amountFormat], ['Outlet', 'outlet_id'], ['Created', 'created_at', 'date'], ['Updated', 'updated_at', 'date']] }} /></div> : <form onSubmit={onSubmit} className="space-y-5 mt-6">
            <div className="space-y-2"><Label>{config.primary}</Label><Input value={form.title} onChange={e => setForm({ ...form, title: e.target.value })} required /></div>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              <div className="space-y-2">
                <Label>Business</Label>
                <Select value={form.business_id || 'none'} onValueChange={value => setForm({ ...form, business_id: value === 'none' ? '' : value })}>
                  <SelectTrigger><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="none">Platform-wide</SelectItem>
                    {(businesses || []).map(biz => <SelectItem key={biz.id} value={biz.id}>{biz.name}</SelectItem>)}
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-2">
                <Label>Status</Label>
                <Select value={form.status || statuses[0] || 'active'} onValueChange={status => setForm({ ...form, status })}>
                  <SelectTrigger><SelectValue /></SelectTrigger>
                  <SelectContent>{statuses.map(status => <SelectItem key={status} value={status}>{status.replace(/_/g, ' ')}</SelectItem>)}</SelectContent>
                </Select>
              </div>
            </div>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              <div className="space-y-2"><Label>{config.category}</Label><Input value={form.category} onChange={e => setForm({ ...form, category: e.target.value })} /></div>
              <div className="space-y-2"><Label>{config.owner}</Label><Input value={form.owner_name} onChange={e => setForm({ ...form, owner_name: e.target.value })} /></div>
            </div>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              <div className="space-y-2"><Label>{config.contact}</Label><Input value={form.contact} onChange={e => setForm({ ...form, contact: e.target.value })} /></div>
              <div className="space-y-2"><Label>{config.amount}</Label><Input type="number" step="0.01" value={form.amount} onChange={e => setForm({ ...form, amount: e.target.value })} /></div>
            </div>
            {resource === 'sales-orders' && (
              <>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  <div className="space-y-2">
                    <Label>Payment Status</Label>
                    <Select value={form.payment_status || 'pending'} onValueChange={value => setForm({ ...form, payment_status: value })}>
                      <SelectTrigger><SelectValue /></SelectTrigger>
                      <SelectContent>
                        {['pending', 'paid', 'partial', 'failed', 'refunded'].map(value => <SelectItem key={value} value={value}>{value}</SelectItem>)}
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="space-y-2"><Label>Receipt Number</Label><Input value={form.receipt_number} onChange={e => setForm({ ...form, receipt_number: e.target.value })} /></div>
                </div>
                <div className="space-y-2"><Label>Invoice Number</Label><Input value={form.invoice_number} onChange={e => setForm({ ...form, invoice_number: e.target.value })} /></div>
                <div className="space-y-2">
                  <Label>Order Items</Label>
                  <StructuredRecordEditor label="Order item" text={form.order_items_text} template={{ name: '', quantity: 1, price: 0 }} onChange={value => setForm({ ...form, order_items_text: value })} />
                </div>
              </>
            )}
            {resource === 'payments' && (
              <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                <div className="space-y-2">
                  <Label>Payment Method</Label>
                  <Select value={form.payment_method || 'cash'} onValueChange={value => setForm({ ...form, payment_method: value, category: value })}>
                    <SelectTrigger><SelectValue /></SelectTrigger>
                    <SelectContent>
                      {['cash', 'card', 'upi', 'manual'].map(value => <SelectItem key={value} value={value}>{value.toUpperCase()}</SelectItem>)}
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-2">
                  <Label>Payment Status</Label>
                  <Select value={form.payment_status || form.status || 'pending'} onValueChange={value => setForm({ ...form, payment_status: value, status: value })}>
                    <SelectTrigger><SelectValue /></SelectTrigger>
                    <SelectContent>
                      {['pending', 'paid', 'failed', 'refunded', 'reconciled'].map(value => <SelectItem key={value} value={value}>{value}</SelectItem>)}
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-2">
                  <Label>Refund Status</Label>
                  <Select value={form.refund_status || 'none'} onValueChange={value => setForm({ ...form, refund_status: value })}>
                    <SelectTrigger><SelectValue /></SelectTrigger>
                    <SelectContent>
                      {['none', 'requested', 'approved', 'refunded', 'rejected'].map(value => <SelectItem key={value} value={value}>{value}</SelectItem>)}
                    </SelectContent>
                  </Select>
                </div>
              </div>
            )}
            {resource === 'inventory' && (
              <>
                <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                  <div className="space-y-2">
                    <Label>Stock Movement</Label>
                    <Select value={form.movement_type || 'stock_in'} onValueChange={value => setForm({ ...form, movement_type: value })}>
                      <SelectTrigger><SelectValue /></SelectTrigger>
                      <SelectContent>
                        {['stock_in', 'stock_out', 'adjustment', 'wastage'].map(value => <SelectItem key={value} value={value}>{value.replace(/_/g, ' ')}</SelectItem>)}
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="space-y-2"><Label>Movement Quantity</Label><Input type="number" step="0.01" value={form.movement_quantity} onChange={e => setForm({ ...form, movement_quantity: e.target.value })} /></div>
                  <div className="space-y-2"><Label>Reorder Level</Label><Input type="number" step="0.01" value={form.reorder_level} onChange={e => setForm({ ...form, reorder_level: e.target.value })} /></div>
                </div>
                <div className="space-y-2">
                  <Label>Stock by outlet</Label>
                  <StructuredRecordEditor label="Outlet stock" kind="object" template={0} text={form.stock_by_outlet_text} outlets={outletOptions} onChange={value => setForm({ ...form, stock_by_outlet_text: value })} />
                </div>
                {inventoryMovements.length > 0 && (
                  <div className="space-y-2">
                    <Label>Inventory Movements</Label>
                    <div className="border border-zinc-200 rounded-md divide-y divide-zinc-100 max-h-40 overflow-auto">
                      {inventoryMovements.map(move => (
                        <div key={move.id} className="px-3 py-2 text-xs flex items-center justify-between gap-3">
                          <span className="font-medium text-zinc-700">{move.movement_type?.replace(/_/g, ' ')}</span>
                          <span className="text-zinc-600">{formatAmount(move.quantity)}</span>
                          <span className="text-zinc-400">{formatDate(move.created_at)}</span>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </>
            )}
            {resource === 'customers' && (
              <>
                <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                  <div className="space-y-2"><Label>Phone</Label><Input value={form.phone} onChange={e => setForm({ ...form, phone: e.target.value })} /></div>
                  <div className="space-y-2"><Label>Email</Label><Input type="email" value={form.email} onChange={e => setForm({ ...form, email: e.target.value })} /></div>
                  <div className="space-y-2"><Label>Loyalty Points</Label><Input type="number" step="1" value={form.loyalty_points} onChange={e => setForm({ ...form, loyalty_points: e.target.value })} /></div>
                </div>
                <div className="space-y-2">
                  <Label>Recorded order history</Label>
                  <StructuredRecordEditor label="Order" text={form.order_history_text} template={{ order: '', total: 0, date: '' }} fields={{ order: { label: 'Order reference' }, total: { label: 'Total' }, date: { label: 'Date' } }} onChange={value => setForm({ ...form, order_history_text: value })} />
                </div>
                {customerHistory && (
                  <div className="space-y-2">
                    <Label>Matched Order History</Label>
                    <div className="border border-zinc-200 rounded-md divide-y divide-zinc-100 max-h-40 overflow-auto">
                      {[...(customerHistory.orders || []), ...(customerHistory.saved_history || [])].slice(0, historyLimit).map((order, index) => (
                        <div key={order.id || index} className="px-3 py-2 text-xs flex items-center justify-between gap-3">
                          <span className="font-medium text-zinc-700">{order.title || order.order || order.contact || `Order ${index + 1}`}</span>
                          <span className="text-zinc-600">{displayValue(order.amount ?? order.total, 'money', recordCurrency(order))}</span>
                          <span className="text-zinc-400">{formatDate(order.created_at || order.date)}</span>
                        </div>
                      ))}
                    </div>
                    <p className="text-xs text-zinc-500">Showing {Math.min(historyLimit, (customerHistory.orders || []).length + (customerHistory.saved_history || []).length)} of {(customerHistory.pagination?.total ?? (customerHistory.orders || []).length) + (customerHistory.saved_history || []).length} history records</p>
                    {(historyLimit < (customerHistory.orders || []).length + (customerHistory.saved_history || []).length || customerHistory.pagination?.has_more) && <Button type="button" variant="outline" size="sm" disabled={historyLoading} onClick={onShowMoreHistory}>{historyLoading ? 'Loading history…' : 'Show more history'}</Button>}
                  </div>
                )}
              </>
            )}
            {resource === 'tables' && (
              <>
                <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                  <div className="space-y-2"><Label>Dining Area</Label><Input value={form.dining_area} onChange={e => setForm({ ...form, dining_area: e.target.value })} /></div>
                  <div className="space-y-2">
                    <Label>Table Status</Label>
                    <Select value={form.table_status || 'available'} onValueChange={value => setForm({ ...form, table_status: value, status: value })}>
                      <SelectTrigger><SelectValue /></SelectTrigger>
                      <SelectContent>{['available', 'occupied', 'reserved', 'blocked'].map(value => <SelectItem key={value} value={value}>{value}</SelectItem>)}</SelectContent>
                    </Select>
                  </div>
                  <div className="space-y-2"><Label>Table QR Assignment</Label><Input value={form.table_qr_code} onChange={e => setForm({ ...form, table_qr_code: e.target.value })} /></div>
                </div>
                <div className="space-y-2">
                  <Label>Reservations</Label>
                  <StructuredRecordEditor label="Reservation" text={form.reservations_text} template={{ name: '', time: '', guests: 1 }} onChange={value => setForm({ ...form, reservations_text: value })} />
                </div>
              </>
            )}
            {resource === 'kitchen-kot' && (
              <>
                <div className="space-y-2"><Label>Chef</Label><Input value={form.chef_name} onChange={e => setForm({ ...form, chef_name: e.target.value })} /></div>
                <div className="space-y-2">
                  <Label>Kitchen ticket items</Label>
                  <StructuredRecordEditor label="Item" text={form.ticket_items_text} template={{ name: '', qty: 1, status: 'preparing' }} fields={{ qty: { label: 'Quantity' } }} onChange={value => setForm({ ...form, ticket_items_text: value })} />
                </div>
                <div className="space-y-2">
                  <Label>Item preparation status</Label>
                  <StructuredRecordEditor label="Item status" kind="object" template="preparing" text={form.item_statuses_text} onChange={value => setForm({ ...form, item_statuses_text: value })} />
                </div>
              </>
            )}
            {resource === 'taxes-charges' && (
              <>
                <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                  <div className="space-y-2"><Label>Tax Rate %</Label><Input type="number" step="0.01" value={form.tax_rate} onChange={e => setForm({ ...form, tax_rate: e.target.value })} /></div>
                  <div className="space-y-2"><Label>Service Charge</Label><Input type="number" step="0.01" value={form.service_charge} onChange={e => setForm({ ...form, service_charge: e.target.value })} /></div>
                  <div className="space-y-2"><Label>Packaging Charge</Label><Input type="number" step="0.01" value={form.packaging_charge} onChange={e => setForm({ ...form, packaging_charge: e.target.value })} /></div>
                </div>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  <div className="space-y-2"><Label>Delivery Charge</Label><Input type="number" step="0.01" value={form.delivery_charge} onChange={e => setForm({ ...form, delivery_charge: e.target.value })} /></div>
                  <div className="space-y-2">
                    <Label>Tax Mode</Label>
                    <Select value={form.tax_mode || 'exclusive'} onValueChange={value => setForm({ ...form, tax_mode: value })}>
                      <SelectTrigger><SelectValue /></SelectTrigger>
                      <SelectContent>
                        <SelectItem value="inclusive">Inclusive tax</SelectItem>
                        <SelectItem value="exclusive">Exclusive tax</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                </div>
              </>
            )}
            {resource === 'discounts-coupons' && (
              <>
                <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                  <div className="space-y-2"><Label>Coupon Code</Label><Input value={form.coupon_code} onChange={e => setForm({ ...form, coupon_code: e.target.value.toUpperCase() })} /></div>
                  <div className="space-y-2">
                    <Label>Discount Type</Label>
                    <Select value={form.discount_type || 'percentage'} onValueChange={value => setForm({ ...form, discount_type: value })}>
                      <SelectTrigger><SelectValue /></SelectTrigger>
                      <SelectContent>
                        <SelectItem value="percentage">Percentage</SelectItem>
                        <SelectItem value="fixed">Fixed</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="space-y-2"><Label>Discount Value</Label><Input type="number" step="0.01" value={form.discount_value} onChange={e => setForm({ ...form, discount_value: e.target.value })} /></div>
                </div>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  <div className="space-y-2">
                    <Label>Applies To</Label>
                    <Select value={form.applies_to || 'item'} onValueChange={value => setForm({ ...form, applies_to: value })}>
                      <SelectTrigger><SelectValue /></SelectTrigger>
                      <SelectContent>
                        <SelectItem value="item">Item</SelectItem>
                        <SelectItem value="category">Category</SelectItem>
                        <SelectItem value="cart">Cart</SelectItem>
                        <SelectItem value="customer">Customer</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="space-y-2"><Label>Usage Limit</Label><Input type="number" step="1" value={form.usage_limit} onChange={e => setForm({ ...form, usage_limit: e.target.value })} /></div>
                </div>
              </>
            )}
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              <div className="space-y-2"><Label>Outlet ID</Label><Input value={form.outlet_id} onChange={e => setForm({ ...form, outlet_id: e.target.value })} placeholder="Optional outlet id" /></div>
              <div className="space-y-2"><Label>Due Date</Label><Input type="date" value={form.due_date} onChange={e => setForm({ ...form, due_date: e.target.value })} /></div>
            </div>
            <div className="space-y-2"><Label>{config.notes}</Label><Textarea value={form.notes} onChange={e => setForm({ ...form, notes: e.target.value })} /></div>
            <Button type="submit" className="w-full bg-blue-600 hover:bg-blue-700">{editing ? 'Update Record' : 'Create Record'}</Button>
          </form>}
        </SheetContent>
      </Sheet>
    </>
  );
}
