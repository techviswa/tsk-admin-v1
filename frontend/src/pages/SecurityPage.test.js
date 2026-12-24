import React, { act } from 'react';
import { createRoot } from 'react-dom/client';
import SecurityPage, { recoveryCodesText } from './SecurityPage';
import api from '@/lib/api';

jest.mock('@/lib/api', () => ({ __esModule: true, default: { get: jest.fn(), post: jest.fn() }, formatApiError: (e) => e?.message || 'failed' }));
jest.mock('sonner', () => ({ toast: { success: jest.fn(), error: jest.fn() } }));
jest.mock('@/contexts/AuthContext', () => ({ useAuth: () => ({ user: { id: 'root', email: 'posviswa@gmail.com' }, refreshUser: jest.fn() }) }));
jest.mock('@/components/ChangePasswordCard', () => () => null);

let root, element;
beforeEach(() => { global.IS_REACT_ACT_ENVIRONMENT = true; jest.clearAllMocks(); element = document.createElement('div'); document.body.appendChild(element); root = createRoot(element); });
afterEach(async () => { await act(async () => root.unmount()); element.remove(); });

const type = (input, value) => {
  Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set.call(input, value);
  input.dispatchEvent(new Event('input', { bubbles: true }));
};
const click = async (el) => { await act(async () => { el.dispatchEvent(new MouseEvent('click', { bubbles: true })); }); };

test('setup walks through three steps and shows recovery codes that must be saved', async () => {
  api.get.mockResolvedValue({ data: { enabled: false, recovery_codes_remaining: 0, required: false } });
  api.post.mockImplementation((url) => Promise.resolve({ data: url === '/auth/mfa/setup'
    ? { secret: 'ABCDEF', qr_data_uri: 'data:image/png;base64,x' }
    : { enabled: true, recovery_codes: ['aaaa-bbbb', 'cccc-dddd'] } }));
  await act(async () => root.render(<SecurityPage />));
  expect(element.querySelector('[data-testid="mfa-badge"]').textContent).toBe('Off');
  await click(element.querySelector('[data-testid="mfa-start"]'));
  expect(element.textContent).toContain('Install an authenticator app');
  expect(element.textContent).toContain('scan this code');
  await act(async () => type(element.querySelector('[data-testid="mfa-code"]'), '123 456'));
  await act(async () => { element.querySelector('[data-testid="mfa-setup-form"]').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })); });
  expect(api.post).toHaveBeenCalledWith('/auth/mfa/enable', { code: '123456' });
  expect(element.querySelector('[data-testid="recovery-codes"]').textContent).toContain('aaaa-bbbb');
  expect(element.querySelector('[data-testid="codes-done"]').disabled).toBe(true);
  await click(element.querySelector('[data-testid="codes-saved"]'));
  expect(element.querySelector('[data-testid="codes-done"]').disabled).toBe(false);
});

test('when on, it shows codes left and offers new codes', async () => {
  api.get.mockResolvedValue({ data: { enabled: true, recovery_codes_remaining: 2, required: true } });
  await act(async () => root.render(<SecurityPage />));
  expect(element.querySelector('[data-testid="codes-left"]').textContent).toContain('Make new ones soon');
  expect(element.querySelector('[data-testid="renew-form"]')).not.toBeNull();
  expect(element.textContent).toContain('cannot be turned off');
});

test('the saved file says what the codes are for', () => {
  const text = recoveryCodesText(['a-1', 'b-2'], 'x@y.in');
  expect(text).toContain('x@y.in');
  expect(text.split('\n').slice(-2)).toEqual(['a-1', 'b-2']);
});
