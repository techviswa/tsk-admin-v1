// The same heading on every page that shows data copied from the POS.
import { Button } from '@/components/ui/button';
import { RefreshCw } from 'lucide-react';

export default function PosPageHeader({ icon: Icon, title, about, businessName, onRefresh, refreshing, refreshDisabled, children }) {
  return (
    <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
      <div className="min-w-0">
        <div className="flex items-center gap-2">
          {Icon && <Icon className="h-6 w-6 text-blue-600 shrink-0" />}
          <h1 className="text-2xl font-heading font-semibold text-zinc-950 tracking-tight">{title}</h1>
        </div>
        {about && <p className="mt-1 text-sm text-zinc-700">{about}</p>}
        <p className="mt-1 text-sm text-zinc-500">{businessName || 'All restaurants'} · a read-only copy from the POS. Make changes in the POS app.</p>
        {children}
      </div>
      <Button variant="outline" onClick={onRefresh} disabled={refreshing || refreshDisabled} className="h-10 sm:h-9 gap-1.5 self-start shrink-0">
        <RefreshCw className={`h-4 w-4 ${refreshing ? 'animate-spin' : ''}`} />Refresh from POS
      </Button>
    </div>
  );
}
