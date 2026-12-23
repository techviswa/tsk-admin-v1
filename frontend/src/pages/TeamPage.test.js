import React, { act } from 'react';
import { createRoot } from 'react-dom/client';
import TeamPage from './TeamPage';
import api from '@/lib/api';
import { ALL_NAV_ITEMS } from '@/lib/navigation';
import { hasPlatformPermission } from '@/lib/permissions';

jest.mock('@/lib/api', () => ({ __esModule: true, default: { get: jest.fn(), post: jest.fn(), patch: jest.fn() }, formatApiError: (e) => e?.message || 'failed' }));
jest.mock('sonner', () => ({ toast: { success: jest.fn(), error: jest.fn() } }));
jest.mock('@/contexts/AuthContext', () => ({ useAuth: () => ({ user: { id: 'root' } }) }));

let root, element;
beforeEach(() => { global.IS_REACT_ACT_ENVIRONMENT = true; jest.clearAllMocks(); element = document.createElement('div'); document.body.appendChild(element); root = createRoot(element); });
afterEach(async () => { await act(async () => root.unmount()); element.remove(); });

const team = (emailReady = true) => ({ data: {
  email_ready: emailReady,
  roles: [{ value: 'platform_admin', label: 'Super admin' }, { value: 'platform_finance', label: 'Finance' }],
  members: [
    { id: 'root', name: 'Viswa', email: 'posviswa@gmail.com', role: 'platform_admin', role_label: 'Super admin', status: 'active', mfa_enabled: false },
    { id: 'p1', name: 'Priya', email: 'priya@taskoora.com', role: 'platform_finance', role_label: 'Finance', status: 'active', invite_pending: true, mfa_enabled: false },
  ],
} });

test('lists the team with status and marks you', async () => {
  api.get.mockResolvedValue(team());
  await act(async () => root.render(<TeamPage />));
  expect(element.querySelector('[data-testid="member-root"]').textContent).toContain('(you)');
  expect(element.querySelector('[data-testid="member-p1"]').textContent).toContain('Invited');
  expect(element.querySelector('[data-testid="invite-btn"]').disabled).toBe(false);
});

test('inviting is off until email is set up', async () => {
  api.get.mockResolvedValue(team(false));
  await act(async () => root.render(<TeamPage />));
  expect(element.querySelector('[data-testid="invite-btn"]').disabled).toBe(true);
  expect(element.textContent).toContain('Email is not set up');
});

test('only super admins see the menu entry', () => {
  const item = ALL_NAV_ITEMS.find(i => i.path === '/team');
  expect(hasPlatformPermission({ platform_permissions: ['*'] }, item.permission)).toBe(true);
  expect(hasPlatformPermission({ platform_permissions: ['users.read', 'audit.read'] }, item.permission)).toBe(false);
});
