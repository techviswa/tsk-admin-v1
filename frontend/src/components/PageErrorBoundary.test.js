import React, { act } from 'react';
import { createRoot } from 'react-dom/client';
import * as Sentry from '@sentry/react';
import PageErrorBoundary, { isOutdatedPageError } from '@/components/PageErrorBoundary';

jest.mock('@sentry/react', () => ({ captureException: jest.fn() }));

function Broken({ error }) {
  throw error;
}

let root, element, consoleError;
beforeEach(() => {
  global.IS_REACT_ACT_ENVIRONMENT = true;
  consoleError = jest.spyOn(console, 'error').mockImplementation(() => {});
  sessionStorage.clear();
  element = document.createElement('div');
  root = createRoot(element, { onCaughtError: () => {} });
});
afterEach(async () => {
  await act(async () => root.unmount());
  consoleError.mockRestore();
  jest.clearAllMocks();
});

test('a crashing page shows a message and is reported, instead of a blank screen', async () => {
  await act(async () => root.render(<PageErrorBoundary resetKey="/a"><Broken error={new Error('boom')} /></PageErrorBoundary>));
  const alert = element.querySelector('[role="alert"]');
  expect(alert.textContent).toContain('This page could not be shown');
  expect(alert.querySelector('button').textContent).toBe('Reload');
  expect(alert.querySelector('a').getAttribute('href')).toBe('/');
  expect(Sentry.captureException).toHaveBeenCalledTimes(1);
});

test('moving to another page clears the error', async () => {
  await act(async () => root.render(<PageErrorBoundary resetKey="/a"><Broken error={new Error('boom')} /></PageErrorBoundary>));
  await act(async () => root.render(<PageErrorBoundary resetKey="/b"><p>Fine page</p></PageErrorBoundary>));
  expect(element.textContent).toBe('Fine page');
});

test('a page file missing after an update asks for a reload, without looping', async () => {
  sessionStorage.setItem('admincore_reloaded_for_update', '1'); // the one automatic reload already happened
  const outdated = Object.assign(new Error('Loading chunk 42 failed.'), { name: 'ChunkLoadError' });
  await act(async () => root.render(<PageErrorBoundary resetKey="/a"><Broken error={outdated} /></PageErrorBoundary>));
  expect(element.querySelector('[role="alert"]').textContent).toContain('A new version is ready');
  expect(isOutdatedPageError(outdated)).toBe(true);
  expect(isOutdatedPageError(new Error('boom'))).toBe(false);
});
