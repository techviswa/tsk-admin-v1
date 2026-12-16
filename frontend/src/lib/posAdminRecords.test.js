import { EMPTY_FORM, formToPayload, recordToForm } from './posAdminRecords';

jest.mock('lucide-react', () => new Proxy({}, { get: () => () => null }));

test('a record survives the round trip through the edit form', () => {
  const record = { title: 'Rice', business_id: 'b1', amount: 12.5, stock_by_outlet: { o1: 4 }, order_items: [{ name: 'x', quantity: 1 }], status: 'active' };
  const { payload, error } = formToPayload(recordToForm(record, ['active']));
  expect(error).toBeUndefined();
  expect(payload).toMatchObject({ title: 'Rice', business_id: 'b1', amount: 12.5, stock_by_outlet: { o1: 4 }, order_items: [{ name: 'x', quantity: 1 }], outlet_id: null, metadata: {} });
  expect(payload).not.toHaveProperty('stock_by_outlet_text');
});

test('empty numbers become null and unreadable details are reported, not sent', () => {
  expect(formToPayload({ ...EMPTY_FORM, title: 'T' }).payload).toMatchObject({ amount: null, tax_rate: null, usage_limit: null });
  expect(formToPayload({ ...EMPTY_FORM, stock_by_outlet_text: '{bad' }).error).toMatch(/outlet stock/);
  expect(formToPayload({ ...EMPTY_FORM, order_items_text: '[bad' }).error).toMatch(/could not be read/);
});
