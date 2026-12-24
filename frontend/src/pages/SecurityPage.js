import { useState, useEffect, useCallback } from 'react';
import { toast } from 'sonner';
import api, { formatApiError } from '@/lib/api';
import { useAuth } from '@/contexts/AuthContext';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Badge } from '@/components/ui/badge';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { ShieldCheck, ShieldAlert, Copy, Download } from 'lucide-react';
import ChangePasswordCard from '@/components/ChangePasswordCard';

export function recoveryCodesText(codes, email) {
  return [
    'Taskoora admin panel: recovery codes',
    `Account: ${email}`,
    `Made: ${new Date().toLocaleString('en-IN')}`,
    '',
    'Each code works once, instead of the 6-digit code, if you lose your phone.',
    '',
    ...codes,
  ].join('\n');
}

function Step({ n, title, children }) {
  return (
    <div className="flex gap-3">
      <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-blue-600 text-xs font-semibold text-white">{n}</span>
      <div className="space-y-2 min-w-0 flex-1"><p className="text-sm font-medium text-zinc-900">{title}</p>{children}</div>
    </div>
  );
}

function RecoveryCodes({ codes, email, onDone }) {
  const [saved, setSaved] = useState(false);
  const text = recoveryCodesText(codes, email);
  const copy = async () => {
    try { await navigator.clipboard.writeText(text); toast.success('Recovery codes copied'); } catch { toast.error('Copy did not work. Use Download instead.'); }
  };
  const download = () => {
    const link = document.createElement('a');
    link.href = URL.createObjectURL(new Blob([text], { type: 'text/plain' }));
    link.download = 'taskoora-recovery-codes.txt';
    link.click();
    URL.revokeObjectURL(link.href);
  };
  return (
    <div className="rounded-md border border-amber-200 bg-amber-50 p-4 space-y-3" data-testid="recovery-codes">
      <div>
        <p className="text-sm font-medium text-amber-900">Save these recovery codes now. They are shown only once.</p>
        <p className="text-xs text-amber-800">If you lose your phone, each code lets you sign in one time. Keep them in your password manager, not on the phone.</p>
      </div>
      <ul className="grid grid-cols-2 gap-1 font-mono text-sm">{codes.map(c => <li key={c}>{c}</li>)}</ul>
      <div className="flex flex-wrap gap-2">
        <Button type="button" variant="outline" size="sm" onClick={copy}><Copy className="h-3.5 w-3.5 mr-1.5" />Copy</Button>
        <Button type="button" variant="outline" size="sm" onClick={download}><Download className="h-3.5 w-3.5 mr-1.5" />Download</Button>
      </div>
      <label className="flex items-center gap-2 text-sm text-amber-900">
        <input type="checkbox" checked={saved} onChange={e => setSaved(e.target.checked)} data-testid="codes-saved" /> I have saved them somewhere safe
      </label>
      <Button type="button" size="sm" disabled={!saved} onClick={onDone} data-testid="codes-done">Done</Button>
    </div>
  );
}

export default function SecurityPage() {
  const { user, refreshUser } = useAuth();
  const [status, setStatus] = useState(null);
  const [setup, setSetup] = useState(null);
  const [code, setCode] = useState('');
  const [recoveryCodes, setRecoveryCodes] = useState(null);
  const [password, setPassword] = useState('');
  const [renewCode, setRenewCode] = useState('');
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const { data } = await api.get('/auth/mfa/status');
      setStatus(data);
    } catch (err) { toast.error(formatApiError(err)); }
  }, []);

  useEffect(() => { load(); }, [load]);

  const run = async (action) => {
    setBusy(true);
    try { await action(); } catch (err) { toast.error(formatApiError(err)); } finally { setBusy(false); }
  };

  const startSetup = () => run(async () => {
    const { data } = await api.post('/auth/mfa/setup');
    setSetup(data);
    setCode('');
  });

  const enable = (e) => {
    e.preventDefault();
    return run(async () => {
      const { data } = await api.post('/auth/mfa/enable', { code: code.replace(/\s/g, '') });
      setRecoveryCodes(data.recovery_codes);
      setSetup(null);
      setCode('');
      toast.success('Two-step login is on');
      await load();
      await refreshUser();
    });
  };

  const renew = (e) => {
    e.preventDefault();
    return run(async () => {
      const { data } = await api.post('/auth/mfa/recovery-codes', { code: renewCode.replace(/\s/g, '') });
      setRecoveryCodes(data.recovery_codes);
      setRenewCode('');
      toast.success('New recovery codes made. The old ones no longer work.');
      await load();
    });
  };

  const disable = (e) => {
    e.preventDefault();
    return run(async () => {
      await api.post('/auth/mfa/disable', { password, code: code.replace(/\s/g, '') });
      setPassword('');
      setCode('');
      toast.success('Two-step login is off');
      await load();
      await refreshUser();
    });
  };

  const enabled = Boolean(status?.enabled);
  const fewCodesLeft = enabled && status?.recovery_codes_remaining <= 3;

  return (
    <div className="space-y-6 max-w-2xl" data-testid="security-page">
      <div>
        <h1 className="text-2xl font-heading font-semibold text-zinc-950 tracking-tight">Account security</h1>
        <p className="text-sm text-zinc-500 mt-0.5">Signed in as {user?.email}</p>
      </div>

      {user?.mfa_enrollment_required && !enabled && (
        <div role="alert" className="flex items-start gap-2 text-sm text-amber-800 bg-amber-50 border border-amber-200 rounded-md px-3 py-2">
          <ShieldAlert className="h-4 w-4 mt-0.5 shrink-0" />
          <span>Two-step login is required for the Taskoora team. Set it up below to keep using the admin panel.</span>
        </div>
      )}

      <Card className="border-zinc-200 shadow-sm">
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-base">
            <ShieldCheck className="h-4 w-4" /> Two-step login
            <Badge className={enabled ? 'bg-emerald-100 text-emerald-700 border-emerald-200' : 'bg-zinc-100 text-zinc-600 border-zinc-200'} data-testid="mfa-badge">
              {status ? (enabled ? 'On' : 'Off') : '…'}
            </Badge>
          </CardTitle>
          <CardDescription>
            After your password, you also type a 6-digit code from an app on your phone. Someone who steals your password still cannot get in.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-5">
          {recoveryCodes && <RecoveryCodes codes={recoveryCodes} email={user?.email} onDone={() => setRecoveryCodes(null)} />}

          {!enabled && !setup && (
            <Button onClick={startSetup} disabled={busy} className="bg-blue-600 hover:bg-blue-700" data-testid="mfa-start">Set up two-step login</Button>
          )}

          {!enabled && setup && (
            <form onSubmit={enable} className="space-y-5" data-testid="mfa-setup-form">
              <Step n={1} title="Install an authenticator app on your phone">
                <p className="text-sm text-zinc-600">Google Authenticator or Microsoft Authenticator (free, from the Play Store or App Store). If you use 1Password or Bitwarden, they work too.</p>
              </Step>
              <Step n={2} title="In the app, tap + and scan this code">
                {setup.qr_data_uri && <img src={setup.qr_data_uri} alt="QR code to scan with your authenticator app" className="w-44 h-44 border border-zinc-200 rounded-md" />}
                <details className="text-sm text-zinc-600">
                  <summary className="cursor-pointer">Can't scan? Type this key instead</summary>
                  <p className="mt-1 font-mono text-sm break-all bg-zinc-50 border border-zinc-200 rounded px-2 py-1" data-testid="mfa-secret">{setup.secret}</p>
                </details>
              </Step>
              <Step n={3} title="Type the 6-digit code the app now shows">
                <Input id="mfa-code" aria-label="6-digit code from the app" inputMode="numeric" autoComplete="one-time-code" maxLength={7} className="max-w-[10rem] font-mono tracking-widest"
                  value={code} onChange={e => setCode(e.target.value)} required data-testid="mfa-code" />
                <p className="text-xs text-zinc-500">The code changes every 30 seconds. If it is refused, wait for the next one.</p>
              </Step>
              <div className="flex gap-2">
                <Button type="submit" disabled={busy} className="bg-blue-600 hover:bg-blue-700" data-testid="mfa-enable">{busy ? 'Checking…' : 'Turn on two-step login'}</Button>
                <Button type="button" variant="outline" onClick={() => setSetup(null)}>Cancel</Button>
              </div>
            </form>
          )}

          {enabled && !recoveryCodes && (
            <div className="space-y-5">
              <p className={`text-sm ${fewCodesLeft ? 'text-amber-800' : 'text-zinc-600'}`} data-testid="codes-left">
                {status.recovery_codes_remaining} recovery codes left.{fewCodesLeft ? ' Make new ones soon.' : ''}
              </p>
              <form onSubmit={renew} className="space-y-2 border-t border-zinc-100 pt-4" data-testid="renew-form">
                <p className="text-sm font-medium text-zinc-900">Make new recovery codes</p>
                <p className="text-xs text-zinc-500">Use this if you lost the list or used most of them. The old codes stop working.</p>
                <div className="flex flex-wrap gap-2">
                  <Input aria-label="Code from your app" placeholder="Code from your app" inputMode="numeric" className="max-w-[12rem]" value={renewCode} onChange={e => setRenewCode(e.target.value)} required />
                  <Button type="submit" variant="outline" disabled={busy}>Make new codes</Button>
                </div>
              </form>
              {!status?.required ? (
                <form onSubmit={disable} className="space-y-3 border-t border-zinc-100 pt-4">
                  <p className="text-sm font-medium text-zinc-900">Turn off two-step login</p>
                  <div className="space-y-2">
                    <Label htmlFor="mfa-disable-password">Password</Label>
                    <Input id="mfa-disable-password" type="password" autoComplete="current-password" value={password} onChange={e => setPassword(e.target.value)} required />
                  </div>
                  <div className="space-y-2">
                    <Label htmlFor="mfa-disable-code">Code from your app, or a recovery code</Label>
                    <Input id="mfa-disable-code" value={code} onChange={e => setCode(e.target.value)} required />
                  </div>
                  <Button type="submit" variant="outline" disabled={busy} className="text-red-600 border-red-200">Turn off two-step login</Button>
                </form>
              ) : (
                <p className="text-sm text-zinc-500 border-t border-zinc-100 pt-4">Two-step login is required for the Taskoora team, so it cannot be turned off. Lost your phone? Use a recovery code, or ask a Super admin to reset it.</p>
              )}
            </div>
          )}
        </CardContent>
      </Card>

      <ChangePasswordCard />
    </div>
  );
}
