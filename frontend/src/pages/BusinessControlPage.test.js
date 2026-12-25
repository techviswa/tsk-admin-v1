import React, { act } from 'react';
import { createRoot } from 'react-dom/client';
import BusinessControlPage from './BusinessControlPage';
import api from '@/lib/api';

let mockUser = { role: 'platform_admin', platform_permissions: ['*'] };
jest.mock('@/components/layout/DashboardLayout', () => ({ useBusiness: () => ({ businesses: [{ id: 'b1', name: 'Cafe' }], selectedBusiness: { id: 'b1', name: 'Cafe' } }) }));
jest.mock('@/contexts/AuthContext', () => ({ useAuth: () => ({ user: mockUser }) }));
jest.mock('@/lib/api', () => ({ __esModule: true, default: { get: jest.fn(), put: jest.fn(), post: jest.fn(), delete: jest.fn() }, formatApiError: String }));
jest.mock('sonner', () => ({ toast: { success: jest.fn(), error: jest.fn() } }));

const control = (live, inSync) => ({
  business: { id: 'b1' }, subscription: { status: 'active' }, plan: { name: 'Business' },
  desired: { plan: 'enterprise', enabled_features: ['billing', 'kot'], limits: { outlets: null } },
  live, in_sync: inSync, delivery: { status: 'synced' }, addons: [],
  feature_catalog: [{ key: 'billing', admin_codes: ['pos.basic'] }, { key: 'kot', admin_codes: ['kot.basic'] }],
  limit_catalog: [{ key: 'outlets', admin_code: 'outlets.max' }],
});
const switches = {
  available: true, version: 'v1', outlet_toggles_enforced: false,
  business: [{ feature_key: 'kot', enabled: true, allowed: true }, { feature_key: 'barcode', enabled: false, allowed: false }],
  outlets: [{ outlet_id: 'o1', outlet_name: 'MG Road', features: [{ feature_key: 'kot', enabled: false, effective: false }] }],
};
function serve(pos, features) {
  api.get.mockImplementation(url => {
    if (url.endsWith('/pos-control')) return Promise.resolve({ data: pos });
    if (url.endsWith('/overrides')) return Promise.resolve({ data: { entitlement_overrides: [], limit_overrides: [] } });
    if (url.endsWith('/pos-features')) return Promise.resolve({ data: features });
    return Promise.resolve({ data: [] });
  });
}

let root, element;
beforeEach(() => {
  global.IS_REACT_ACT_ENVIRONMENT = true;
  jest.clearAllMocks();
  mockUser = { role: 'platform_admin', platform_permissions: ['*'] };
  element = document.createElement('div'); root = createRoot(element);
});
afterEach(async () => { await act(async () => root.unmount()); });

test('shows when the POS matches AdminCore and lists outlet switches', async () => {
  serve(control({ available: true, plan: 'enterprise', enabled_features: ['billing', 'kot'], usage: {} }, true), switches);
  await act(async () => root.render(<BusinessControlPage />));
  expect(element.textContent).toContain('POS matches');
  expect(element.querySelector('[data-testid="switch-row-kot"]').textContent).toContain('Switch off');
  expect(element.textContent).toContain('MG Road');
  expect(element.querySelector('[data-testid="switch-row-barcode"]').textContent).toContain('not in plan');
  expect(element.querySelector('[data-testid="switch-row-barcode"]').textContent).not.toContain('Switch on');
});

test('an unreachable POS or one without feature control is explained, not shown as an error', async () => {
  serve(control({ available: false, reason: 'The POS did not answer' }, null), { available: false, code: 'POS_FEATURE_CONTROL_UNSUPPORTED' });
  await act(async () => root.render(<BusinessControlPage />));
  expect(element.textContent).toContain('POS not reachable');
  expect(element.querySelector('[data-testid="pos-switches-unavailable"]').textContent).toContain('cannot take switch changes from here');
});

test('read-only staff see the state but no change buttons', async () => {
  mockUser = { role: 'platform_auditor', platform_permissions: ['subscriptions.read', 'audit.read'] };
  serve(control({ available: true, plan: 'enterprise', enabled_features: [], usage: {} }, false), switches);
  await act(async () => root.render(<BusinessControlPage />));
  expect(element.textContent).toContain('Waiting for POS to update');
  const buttons = [...element.querySelectorAll('button')].map(b => b.textContent);
  expect(buttons).not.toContain('Force on');
  expect(buttons).not.toContain('Switch off');
  expect(buttons).not.toContain('Grant');
});
