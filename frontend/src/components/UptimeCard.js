import { useEffect, useState } from 'react';
import api from '@/lib/api';
import { Badge } from '@/components/ui/badge';
import { Card, CardContent } from '@/components/ui/card';
import { Radar } from 'lucide-react';

const when = (iso) => (iso ? new Date(iso).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' }) : '—');

export function monitorState(m) {
  if (m.status === 'down') return { label: 'Down', tone: 'bg-red-100 text-red-700 border-red-200' };
  if ((m.consecutive_failures || 0) > 0) return { label: 'Not answering', tone: 'bg-amber-100 text-amber-800 border-amber-200' };
  return { label: 'Up', tone: 'bg-emerald-100 text-emerald-700 border-emerald-200' };
}

// The admin panel checks the POS every 5 minutes and emails one alert after 3 failures in a row.
export default function UptimeCard() {
  const [data, setData] = useState(null);
  useEffect(() => { api.get('/operations/uptime').then(({ data: d }) => setData(d)).catch(() => setData({ monitors: [] })); }, []);
  const monitors = Array.isArray(data?.monitors) ? data.monitors : [];
  return (
    <Card className="shadow-sm" data-testid="uptime-card">
      <CardContent className="p-5 space-y-3">
        <div className="flex items-center gap-2">
          <Radar className="h-4 w-4 text-zinc-500" />
          <p className="text-sm font-medium text-zinc-900">POS watch</p>
          <span className="text-xs text-zinc-500">checked every 5 minutes; one email after 3 failed checks, one when it is back</span>
        </div>
        {data && monitors.length === 0 && <p className="text-sm text-zinc-500">The first check runs a minute after the server starts.</p>}
        {monitors.map(m => {
          const s = monitorState(m);
          return (
            <div key={m.url} className="flex flex-wrap items-center justify-between gap-2 text-sm" data-testid="uptime-row">
              <div><span className="font-medium text-zinc-900">{m.name}</span> <span className="text-xs text-zinc-500">{m.url}</span></div>
              <div className="flex items-center gap-3"><span className="text-xs text-zinc-500">Checked {when(m.last_checked_at)}</span><Badge className={s.tone}>{s.label}</Badge></div>
            </div>
          );
        })}
      </CardContent>
    </Card>
  );
}
