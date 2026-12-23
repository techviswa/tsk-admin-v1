import { useCallback, useEffect, useState } from 'react';
import { toast } from 'sonner';
import api, { formatApiError } from '@/lib/api';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Card, CardContent } from '@/components/ui/card';
import { CheckCircle2, AlertTriangle, DatabaseBackup, Mail } from 'lucide-react';

const when = (iso) => (iso ? new Date(iso).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' }) : '—');
const size = (bytes) => (bytes >= 1048576 ? `${(bytes / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round((bytes || 0) / 1024))} KB`);

// A backup is "fresh" when the last verified one is under 36 hours old (it runs once a night).
export const backupIsFresh = (lastVerified, now = Date.now()) =>
  Boolean(lastVerified?.started_at) && now - new Date(lastVerified.started_at).getTime() < 36 * 3600 * 1000;

function Pill({ ok, okText, badText }) {
  return ok
    ? <Badge className="bg-emerald-100 text-emerald-700 border-emerald-200"><CheckCircle2 className="h-3 w-3 mr-1" />{okText}</Badge>
    : <Badge className="bg-amber-100 text-amber-800 border-amber-200"><AlertTriangle className="h-3 w-3 mr-1" />{badText}</Badge>;
}

export default function BackupsEmailCard() {
  const [backup, setBackup] = useState(null);
  const [emailReady, setEmailReady] = useState(null);
  const [busy, setBusy] = useState('');

  const load = useCallback(async () => {
    try { setBackup((await api.get('/operations/backups')).data || {}); } catch { setBackup({ unavailable: true }); }
    try { setEmailReady(Boolean((await api.get('/auth/config')).data?.password_reset)); } catch { setEmailReady(null); }
  }, []);
  useEffect(() => { load(); }, [load]);

  const act = async (name, fn) => {
    setBusy(name);
    try { await fn(); } catch (err) { toast.error(formatApiError(err)); } finally { setBusy(''); }
  };
  const runBackup = () => act('backup', async () => {
    const { data } = await api.post('/operations/backups/run', {}, { timeout: 180000 });
    toast.success(`Backup saved and checked (${size(data.bytes)}, ${data.documents} records)`);
    await load();
  });
  const testEmail = () => act('email', async () => {
    const { data } = await api.post('/operations/email-test');
    toast.success(`Test email sent to ${data.sent_to}. Check that inbox.`);
  });

  const last = backup?.last_verified;
  const lastRun = backup?.recent?.[0];
  return (
    <Card className="shadow-sm" data-testid="backups-email-card">
      <CardContent className="p-5 grid gap-6 md:grid-cols-2">
        <div className="space-y-2">
          <div className="flex items-center gap-2">
            <DatabaseBackup className="h-4 w-4 text-zinc-500" />
            <p className="text-sm font-medium text-zinc-900">Nightly backup</p>
            {backup && (backup.configured
              ? <Pill ok={backupIsFresh(last)} okText="Up to date" badText={last ? 'Late' : 'None yet'} />
              : <Pill ok={false} badText="Not set up" />)}
          </div>
          {backup?.configured ? (
            <>
              <p className="text-sm text-zinc-600">Last checked backup: <span className="font-medium">{when(last?.started_at)}</span>{last ? ` · ${size(last.bytes)}` : ''}</p>
              {lastRun?.status === 'failed' && <p className="text-sm text-red-700">Last attempt failed: {lastRun.error}</p>}
              <Button size="sm" variant="outline" onClick={runBackup} disabled={busy === 'backup'}>{busy === 'backup' ? 'Backing up…' : 'Back up now'}</Button>
            </>
          ) : <p className="text-sm text-zinc-500">The admin database is not being backed up yet. The storage settings are missing on the server.</p>}
        </div>
        <div className="space-y-2">
          <div className="flex items-center gap-2">
            <Mail className="h-4 w-4 text-zinc-500" />
            <p className="text-sm font-medium text-zinc-900">Email</p>
            {emailReady !== null && <Pill ok={emailReady} okText="Set up" badText="Not set up" />}
          </div>
          <p className="text-sm text-zinc-500">Used for password reset links and payment receipts.</p>
          {emailReady && <Button size="sm" variant="outline" onClick={testEmail} disabled={busy === 'email'}>{busy === 'email' ? 'Sending…' : 'Send me a test email'}</Button>}
        </div>
      </CardContent>
    </Card>
  );
}
