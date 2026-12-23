import { ALL_NAV_ITEMS, NAV_GROUPS, groupForPath, matchesSearch } from './navigation';
import { POS_OPERATIONS } from './posOperations';

jest.mock('lucide-react', () => new Proxy({}, { get: (_, name) => name }));

test('every POS area has exactly one menu entry, and dropped feeds are gone', () => {
  const paths = ALL_NAV_ITEMS.map(item => item.path);
  expect(new Set(paths).size).toBe(paths.length);
  for (const key of Object.keys(POS_OPERATIONS)) expect(paths).toContain(`/pos-admin/${key}`);
  for (const dropped of ['notifications', 'import-export', 'integrations-webhooks']) expect(paths).not.toContain(`/pos-admin/${dropped}`);
});

test('the menu is grouped into a handful of sections', () => {
  expect(NAV_GROUPS.length).toBeLessThanOrEqual(10);
  for (const group of NAV_GROUPS) expect(group.items.length).toBeLessThanOrEqual(12);
});

test('search understands everyday words', () => {
  const find = query => ALL_NAV_ITEMS.filter(item => matchesSearch(item, query)).map(item => item.label);
  expect(find('gst')).toContain('Taxes & charges');
  expect(find('salary')).toContain('Payroll runs');
  expect(find('razorpay')).toContain('Payment gateway');
  expect(find('trial')).toContain('Subscriptions');
});

test('the section of the open page is known, including record pages', () => {
  expect(groupForPath('/pos-admin/payroll')).toBe('staff');
  expect(groupForPath('/businesses/abc')).toBe('customers');
  expect(groupForPath('/')).toBe('home');
});

test('pages that only store settings nobody uses yet are not in the menu', () => {
  const { ALL_NAV_ITEMS } = require('./navigation');
  const paths = ALL_NAV_ITEMS.map(item => item.path);
  expect(paths).not.toContain('/integrations');
  expect(paths).not.toContain('/feature-flags');
});
