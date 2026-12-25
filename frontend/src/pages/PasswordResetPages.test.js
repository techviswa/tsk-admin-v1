import React, { act } from 'react';
import { createRoot } from 'react-dom/client';
import { ForgotPasswordPage, ResetPasswordPage } from './PasswordResetPages';
import BackupsEmailCard, { backupIsFresh } from '@/components/BackupsEmailCard';
import { planLabel } from '@/lib/wording';
import { monitorState } from '@/components/UptimeCard';
import api from '@/lib/api';

jest.mock('@/lib/api', () => ({ __esModule: true, default: { get: jest.fn(), post: jest.fn() }, formatApiError: (e) => e?.message || 'failed' }));
let mockSearch = '';
jest.mock('react-router-dom', () => ({
  Link: ({ to, children, ...rest }) => <a href={to} {...rest}>{children}</a>,
  useNavigate: () => jest.fn(),
  useSearchParams: () => [new URLSearchParams(mockSearch)],
}), { virtual: true });
jest.mock('sonner', () => ({ toast: { success: jest.fn(), error: jest.fn() } }));

let root, element;
beforeEach(() => { global.IS_REACT_ACT_ENVIRONMENT = true; jest.clearAllMocks(); element = document.createElement('div'); document.body.appendChild(element); root = createRoot(element); });
afterEach(async () => { await act(async () => root.unmount()); element.remove(); });

const type = (input, value) => {
  const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
  setter.call(input, value);
  input.dispatchEvent(new Event('input', { bubbles: true }));
};
const submit = async (form) => { await act(async () => { form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })); }); };

test('forgot password sends the email address and shows the neutral reply', async () => {
  api.post.mockResolvedValue({ data: { message: 'If that email belongs to an account, a reset link is on its way.' } });
  await act(async () => root.render(<ForgotPasswordPage />));
  await act(async () => type(element.querySelector('#forgot-email'), 'owner@cafe.in'));
  await submit(element.querySelector('[data-testid="forgot-form"]'));
  expect(api.post).toHaveBeenCalledWith('/auth/forgot-password', { email: 'owner@cafe.in' });
  expect(element.textContent).toContain('If owner@cafe.in has a Taskoora account, a reset link is on its way');
  expect(element.textContent).toContain('Try another email');
});

test('reset password needs matching passwords and sends the token from the link', async () => {
  mockSearch = 'token=abc123';
  api.post.mockResolvedValue({ data: { message: 'Your password has been changed.' } });
  await act(async () => root.render(<ResetPasswordPage />));
  await act(async () => { type(element.querySelector('#reset-password'), 'new-password-1'); type(element.querySelector('#reset-confirm'), 'different-pass'); });
  await submit(element.querySelector('[data-testid="reset-form"]'));
  expect(api.post).not.toHaveBeenCalled();
  expect(element.textContent).toContain('do not match');
  await act(async () => type(element.querySelector('#reset-confirm'), 'new-password-1'));
  await submit(element.querySelector('[data-testid="reset-form"]'));
  expect(api.post).toHaveBeenCalledWith('/auth/reset-password', { token: 'abc123', password: 'new-password-1' });
  expect(element.textContent).toContain('Your password has been changed');
});

test('a reset page without a token explains what to do', async () => {
  mockSearch = '';
  await act(async () => root.render(<ResetPasswordPage />));
  expect(element.textContent).toContain('Ask for a new link');
});

test('backup and email panel shows what is not set up yet', async () => {
  api.get.mockImplementation((url) => Promise.resolve({ data: url === '/auth/config' ? { password_reset: false } : { configured: false, recent: [] } }));
  await act(async () => root.render(<BackupsEmailCard />));
  expect(element.textContent).toContain('not being backed up yet');
  expect(element.textContent).not.toContain('Send me a test email');
});

test('a backup is up to date for 36 hours, and plans use the POS names', () => {
  const now = Date.parse('2026-12-24T12:00:00Z');
  expect(backupIsFresh({ started_at: '2026-12-23T21:30:00Z' }, now)).toBe(true);
  expect(backupIsFresh({ started_at: '2026-12-22T21:30:00Z' }, now)).toBe(false);
  expect(backupIsFresh(null, now)).toBe(false);
  expect([planLabel('pro'), planLabel('business'), planLabel('starter')]).toEqual(['Growth', 'Enterprise', 'Starter']);
});

test('POS watch wording', () => {
  expect(monitorState({ status: 'down' }).label).toBe('Down');
  expect(monitorState({ status: 'up', consecutive_failures: 1 }).label).toBe('Not answering');
  expect(monitorState({ status: 'up', consecutive_failures: 0 }).label).toBe('Up');
});
