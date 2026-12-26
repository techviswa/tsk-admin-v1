import React from 'react';
import * as Sentry from '@sentry/react';

const RELOAD_FLAG = 'admincore_reloaded_for_update';

// After an update the browser may still hold the old page list and ask for files that no longer exist.
export const isOutdatedPageError = (error) => {
  const text = `${error?.name || ''} ${error?.message || ''}`;
  return /ChunkLoadError|Loading chunk [\w-]+ failed|Loading CSS chunk|dynamically imported module/i.test(text);
};

/**
 * Keeps one broken page from blanking the whole console. The error is reported, the person sees what to do,
 * and moving to another page (a new `resetKey`) clears it.
 */
export default class PageErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { error: null };
  }

  static getDerivedStateFromError(error) {
    return { error };
  }

  componentDidCatch(error, info) {
    if (isOutdatedPageError(error)) {
      // One automatic reload picks up the new version; the flag stops a reload loop if that does not help.
      let alreadyReloaded = true;
      try {
        alreadyReloaded = sessionStorage.getItem(RELOAD_FLAG) === '1';
        sessionStorage.setItem(RELOAD_FLAG, '1');
      } catch { /* storage unavailable: show the message instead of reloading */ }
      if (!alreadyReloaded) { window.location.reload(); return; }
    }
    try { Sentry.captureException(error, { contexts: { react: { componentStack: info?.componentStack } } }); } catch { /* reporting must never break the page */ }
  }

  componentDidUpdate(previous) {
    if (this.state.error && previous.resetKey !== this.props.resetKey) this.setState({ error: null });
  }

  render() {
    if (!this.state.error) return this.props.children;
    const outdated = isOutdatedPageError(this.state.error);
    return (
      <div className="min-h-[60vh] flex items-center justify-center p-6" role="alert" data-testid="page-error">
        <div className="max-w-md text-center">
          <h2 className="text-xl font-heading font-semibold text-zinc-950">
            {outdated ? 'A new version is ready' : 'This page could not be shown'}
          </h2>
          <p className="mt-2 text-sm text-zinc-600">
            {outdated
              ? 'Reload to get the latest version. Nothing you saved is lost.'
              : 'Something went wrong while showing this page. Your data is safe and we have been told about it. Reload, or open another page from the menu.'}
          </p>
          <div className="mt-5 flex flex-wrap items-center justify-center gap-3">
            <button type="button" onClick={() => window.location.reload()}
              className="min-h-11 rounded-md bg-blue-600 px-5 text-sm font-medium text-white hover:bg-blue-700">
              Reload
            </button>
            {!outdated && (
              <a href="/" className="inline-flex min-h-11 items-center rounded-md border border-zinc-300 px-5 text-sm font-medium text-zinc-800 hover:bg-zinc-50">
                Go to home
              </a>
            )}
          </div>
        </div>
      </div>
    );
  }
}

// A page that opened normally means the update (if any) has been picked up; allow one automatic reload again later.
export const clearReloadFlag = () => {
  try { sessionStorage.removeItem(RELOAD_FLAG); } catch { /* storage unavailable */ }
};
