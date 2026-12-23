import { useCallback, useEffect, useState } from 'react';
import { toast } from 'sonner';
import api, { formatApiError } from '@/lib/api';
import { useAuth } from '@/contexts/AuthContext';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Badge } from '@/components/ui/badge';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from '@/components/ui/dropdown-menu';
import { MoreHorizontal, UserPlus, Mail, Power, UserCog } from 'lucide-react';

export const ROLE_HELP = {
  platform_admin: 'Everything, including the team and money settings',
  platform_operations: 'Restaurants, setup and the POS connection',
  platform_finance: 'Plans, subscriptions and payments',
  platform_security: 'Team sign-ins and the activity log',
  platform_auditor: 'Can look at everything, change nothing',
};

function StatusBadge({ member }) {
  if (member.status === 'disabled') return <Badge className="bg-zinc-100 text-zinc-600 border-zinc-200">Switched off</Badge>;
  if (member.invite_pending) return <Badge className="bg-amber-100 text-amber-800 border-amber-200">Invited</Badge>;
  return <Badge className="bg-emerald-100 text-emerald-700 border-emerald-200">Active</Badge>;
}

export default function TeamPage() {
  const { user } = useAuth();
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [inviteOpen, setInviteOpen] = useState(false);
  const [form, setForm] = useState({ name: '', email: '', role: 'platform_operations' });
  const [roleFor, setRoleFor] = useState(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try { setData((await api.get('/team')).data); setError(''); } catch (err) { setError(formatApiError(err)); }
  }, []);
  useEffect(() => { load(); }, [load]);

  const run = async (fn) => {
    setBusy(true);
    try { await fn(); await load(); } catch (err) { toast.error(formatApiError(err)); } finally { setBusy(false); }
  };
  const invite = (e) => {
    e.preventDefault();
    run(async () => {
      const { data: res } = await api.post('/team', form);
      toast.success(res.email_sent ? `Invitation emailed to ${res.member.email}` : 'Added, but the email could not be sent. Use "Send sign-in link".');
      setInviteOpen(false); setForm({ name: '', email: '', role: 'platform_operations' });
    });
  };
  const update = (member, change, message) => run(async () => { await api.patch(`/team/${member.id}`, change); toast.success(message); });
  const sendLink = (member) => run(async () => { const { data: res } = await api.post(`/team/${member.id}/send-link`); toast.success(`Link emailed to ${res.sent_to}`); });

  const roles = data?.roles || [];
  return (
    <div className="space-y-6" data-testid="team-page">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-heading font-semibold text-zinc-950 tracking-tight">Taskoora team</h1>
          <p className="text-sm text-zinc-500 mt-0.5">People at Taskoora who can sign in to this admin panel. Restaurant staff are added under each restaurant instead.</p>
        </div>
        <Button onClick={() => setInviteOpen(true)} disabled={!data?.email_ready} className="bg-blue-600 hover:bg-blue-700 gap-2" data-testid="invite-btn">
          <UserPlus className="h-4 w-4" /> Invite someone
        </Button>
      </div>
      {data && !data.email_ready && <p className="text-sm text-amber-800 bg-amber-50 border border-amber-200 rounded-md px-3 py-2">Email is not set up, so invitations cannot be sent yet.</p>}
      {error && <p className="text-sm text-red-700 bg-red-50 border border-red-200 rounded-md px-3 py-2">{error}</p>}

      <div className="bg-white border border-zinc-200 rounded-lg overflow-hidden shadow-sm">
        <Table>
          <TableHeader><TableRow>
            <TableHead>Name</TableHead><TableHead>Role</TableHead><TableHead>Status</TableHead><TableHead>Two-step login</TableHead><TableHead className="w-10" />
          </TableRow></TableHeader>
          <TableBody>
            {!data ? <TableRow><TableCell colSpan={5} className="text-zinc-500">Loading…</TableCell></TableRow>
              : data.members.map(m => {
                const self = m.id === user?.id;
                return (
                  <TableRow key={m.id} data-testid={`member-${m.id}`}>
                    <TableCell><p className="font-medium text-zinc-900">{m.name}{self && <span className="text-zinc-400 font-normal"> (you)</span>}</p><p className="text-xs text-zinc-500">{m.email}</p></TableCell>
                    <TableCell><p className="text-sm">{m.role_label}</p><p className="text-xs text-zinc-500">{ROLE_HELP[m.role]}</p></TableCell>
                    <TableCell><StatusBadge member={m} /></TableCell>
                    <TableCell className="text-sm">{m.mfa_enabled ? 'On' : <span className="text-amber-700">Off</span>}</TableCell>
                    <TableCell>
                      {!self && (
                        <DropdownMenu>
                          <DropdownMenuTrigger asChild><Button variant="ghost" size="icon" className="h-7 w-7" aria-label={`Actions for ${m.name}`}><MoreHorizontal className="h-4 w-4" /></Button></DropdownMenuTrigger>
                          <DropdownMenuContent align="end" className="w-52">
                            <DropdownMenuItem onClick={() => setRoleFor(m)}><UserCog className="h-3.5 w-3.5 mr-2" />Change role</DropdownMenuItem>
                            {m.status !== 'disabled' && <DropdownMenuItem onClick={() => sendLink(m)}><Mail className="h-3.5 w-3.5 mr-2" />{m.invite_pending ? 'Resend invitation' : 'Send sign-in link'}</DropdownMenuItem>}
                            <DropdownMenuSeparator />
                            {m.status === 'disabled'
                              ? <DropdownMenuItem onClick={() => update(m, { status: 'active' }, `${m.name} can sign in again`)}><Power className="h-3.5 w-3.5 mr-2" />Switch access back on</DropdownMenuItem>
                              : <DropdownMenuItem className="text-red-600 focus:text-red-600" onClick={() => update(m, { status: 'disabled' }, `${m.name} is signed out and can no longer sign in`)}><Power className="h-3.5 w-3.5 mr-2" />Switch off access</DropdownMenuItem>}
                          </DropdownMenuContent>
                        </DropdownMenu>
                      )}
                    </TableCell>
                  </TableRow>
                );
              })}
          </TableBody>
        </Table>
      </div>

      <Dialog open={inviteOpen} onOpenChange={setInviteOpen}>
        <DialogContent data-testid="invite-dialog">
          <DialogHeader>
            <DialogTitle>Invite someone to the Taskoora team</DialogTitle>
            <DialogDescription>They get an email to choose their own password. You never see or share it.</DialogDescription>
          </DialogHeader>
          <form onSubmit={invite} className="space-y-3">
            <div className="space-y-1.5"><Label htmlFor="team-name">Name</Label><Input id="team-name" required value={form.name} onChange={e => setForm({ ...form, name: e.target.value })} /></div>
            <div className="space-y-1.5"><Label htmlFor="team-email">Email</Label><Input id="team-email" type="email" required value={form.email} onChange={e => setForm({ ...form, email: e.target.value })} /></div>
            <div className="space-y-1.5">
              <Label htmlFor="team-role">Role</Label>
              <select id="team-role" className="w-full h-9 rounded-md border border-zinc-200 bg-white px-2 text-sm" value={form.role} onChange={e => setForm({ ...form, role: e.target.value })}>
                {roles.map(r => <option key={r.value} value={r.value}>{r.label}</option>)}
              </select>
              <p className="text-xs text-zinc-500">{ROLE_HELP[form.role]}</p>
            </div>
            <DialogFooter><Button type="submit" disabled={busy}>{busy ? 'Sending…' : 'Send invitation'}</Button></DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      <Dialog open={Boolean(roleFor)} onOpenChange={open => !open && setRoleFor(null)}>
        <DialogContent data-testid="role-dialog">
          <DialogHeader>
            <DialogTitle>Change {roleFor?.name}'s role</DialogTitle>
            <DialogDescription>They are signed out and get the new role when they sign in again.</DialogDescription>
          </DialogHeader>
          <div className="space-y-2">
            {roles.map(r => (
              <button key={r.value} type="button" disabled={busy || r.value === roleFor?.role}
                className={`w-full text-left rounded-md border px-3 py-2 ${r.value === roleFor?.role ? 'border-blue-300 bg-blue-50' : 'border-zinc-200 hover:bg-zinc-50'}`}
                onClick={() => { const m = roleFor; setRoleFor(null); update(m, { role: r.value }, `${m.name} is now ${r.label}`); }}>
                <p className="text-sm font-medium">{r.label}{r.value === roleFor?.role ? ' (current)' : ''}</p>
                <p className="text-xs text-zinc-500">{ROLE_HELP[r.value]}</p>
              </button>
            ))}
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}
