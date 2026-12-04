import React, { act } from 'react';
import { createRoot } from 'react-dom/client';
import SystemHealthPage from './SystemHealthPage';
import api from '@/lib/api';

jest.mock('@/lib/api', () => ({ __esModule: true, default: { get: jest.fn() }, formatApiError: () => 'Network down' }));

const report = (healthy) => ({
  healthy, checked_at: '2026-12-04T10:00:00Z', stale_after_seconds: 900,
  queues: { pos_change_jobs: { counts: { synced: 7, pending: 2, failed: healthy ? 0 : 1 }, stale_active: 0, failed: healthy ? 0 : 1 } },
  bridge: { configured: true, healthy, capabilities: { product_commands: 1, outlet_commands: 1, privacy_erasures: 1, frozen_exports: healthy ? 1 : 0 } },
  indexes: { healthy: true, problems: [] },
});

let root, element;
beforeEach(() => { global.IS_REACT_ACT_ENVIRONMENT = true; jest.clearAllMocks(); element = document.createElement('div'); root = createRoot(element); });
afterEach(async () => { await act(async () => root.unmount()); });

test('a healthy system shows queue counts', async () => {
  api.get.mockResolvedValue({ data: report(true) });
  await act(async () => root.render(<SystemHealthPage />));
  const row = element.querySelector('[data-testid="queue-pos_change_jobs"]');
  expect(row.textContent).toContain('POS sync jobs');
  expect(row.textContent).toContain('2');
  expect(row.textContent).toContain('7');
  expect(element.textContent).toContain('All systems healthy');
});

test('a 503 is shown as an unhealthy report, not as a failed page', async () => {
  api.get.mockRejectedValue({ response: { status: 503, data: report(false) } });
  await act(async () => root.render(<SystemHealthPage />));
  expect(element.textContent).toContain('Needs attention');
  expect(element.textContent).toContain('Missing');
  expect(element.textContent).not.toContain('Network down');
});

test('a real failure shows the error', async () => {
  api.get.mockRejectedValue(new Error('x'));
  await act(async () => root.render(<SystemHealthPage />));
  expect(element.textContent).toContain('Network down');
});
