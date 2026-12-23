import { useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import api, { formatApiError } from '@/lib/api';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Card, CardContent } from '@/components/ui/card';
import { AlertCircle, CheckCircle2 } from 'lucide-react';
import { BrandMark } from '@/components/Brand';

function Shell({ title, subtitle, children }) {
  return (
    <div className="flex min-h-screen items-center justify-center bg-zinc-50 p-4">
      <div className="w-full max-w-sm">
        <div className="text-center mb-8">
          <div className="flex justify-center mb-4"><BrandMark size={52} /></div>
          <h1 className="text-2xl font-heading font-semibold text-zinc-950 tracking-tight">{title}</h1>
          <p className="text-sm text-zinc-500 mt-1">{subtitle}</p>
        </div>
        <Card className="shadow-sm border-zinc-200"><CardContent className="pt-6">{children}</CardContent></Card>
        <p className="text-center text-sm mt-6"><Link to="/login" className="text-blue-700 hover:underline">Back to sign in</Link></p>
      </div>
    </div>
  );
}

function Notice({ kind, children }) {
  const error = kind === 'error';
  const Icon = error ? AlertCircle : CheckCircle2;
  return (
    <div role={error ? 'alert' : 'status'} className={`flex items-start gap-2 text-sm rounded-md px-3 py-2 mb-4 border ${error ? 'text-red-600 bg-red-50 border-red-200' : 'text-emerald-800 bg-emerald-50 border-emerald-200'}`}>
      <Icon className="h-4 w-4 mt-0.5 shrink-0" /><span>{children}</span>
    </div>
  );
}

export function ForgotPasswordPage() {
  const [email, setEmail] = useState('');
  const [sentTo, setSentTo] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true); setError('');
    try {
      await api.post('/auth/forgot-password', { email });
      setSentTo(email.trim());
    } catch (err) {
      setError(formatApiError(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Shell title="Forgot your password?" subtitle="We will email you a link to choose a new one">
      {sentTo ? (
        <div data-testid="forgot-sent">
          <Notice kind="ok">If <b>{sentTo}</b> has a Taskoora account, a reset link is on its way. It works for 60 minutes.</Notice>
          <p className="text-sm text-zinc-500">Nothing after 2 minutes? Check your spam folder, and make sure this is the email you sign in with.</p>
          <Button type="button" variant="outline" className="w-full mt-4" onClick={() => setSentTo('')}>Try another email</Button>
        </div>
      ) : (
        <form onSubmit={submit} className="space-y-4" data-testid="forgot-form">
          {error && <Notice kind="error">{error}</Notice>}
          <div className="space-y-2">
            <Label htmlFor="forgot-email">Email</Label>
            <Input id="forgot-email" type="email" autoComplete="email" autoFocus required value={email} onChange={e => setEmail(e.target.value)} />
          </div>
          <Button type="submit" className="w-full bg-blue-600 hover:bg-blue-700" disabled={busy}>{busy ? 'Sending…' : 'Email me a reset link'}</Button>
        </form>
      )}
    </Shell>
  );
}

export function ResetPasswordPage() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const token = params.get('token') || '';
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [error, setError] = useState('');
  const [done, setDone] = useState('');
  const [busy, setBusy] = useState(false);

  const submit = async (e) => {
    e.preventDefault();
    if (password !== confirm) { setError('The two passwords do not match'); return; }
    setBusy(true); setError('');
    try {
      const { data } = await api.post('/auth/reset-password', { token, password });
      setDone(data.message);
      setTimeout(() => navigate('/login'), 2500);
    } catch (err) {
      setError(formatApiError(err));
    } finally {
      setBusy(false);
    }
  };

  if (!token) {
    return <Shell title="Reset link missing" subtitle="Open the link from your email again"><Notice kind="error">This page needs the link from the reset email. <Link to="/forgot-password" className="underline">Ask for a new link</Link>.</Notice></Shell>;
  }
  return (
    <Shell title="Choose a new password" subtitle="At least 10 characters. Other devices will be signed out.">
      {done ? <Notice kind="ok">{done}</Notice> : (
        <form onSubmit={submit} className="space-y-4" data-testid="reset-form">
          {error && <Notice kind="error">{error}</Notice>}
          <div className="space-y-2">
            <Label htmlFor="reset-password">New password</Label>
            <Input id="reset-password" type="password" autoComplete="new-password" minLength={10} required value={password} onChange={e => setPassword(e.target.value)} />
          </div>
          <div className="space-y-2">
            <Label htmlFor="reset-confirm">Type it again</Label>
            <Input id="reset-confirm" type="password" autoComplete="new-password" minLength={10} required value={confirm} onChange={e => setConfirm(e.target.value)} />
          </div>
          <Button type="submit" className="w-full bg-blue-600 hover:bg-blue-700" disabled={busy}>{busy ? 'Saving…' : 'Save new password'}</Button>
        </form>
      )}
    </Shell>
  );
}
