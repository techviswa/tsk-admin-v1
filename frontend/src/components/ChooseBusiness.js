import { useBusiness } from '@/components/layout/DashboardLayout';
import { planLabel } from '@/lib/wording';
import { Building2, ChevronRight } from 'lucide-react';

// One way to pick a restaurant on every page: choosing here also changes the picker at the top.
export default function ChooseBusiness({ title, purpose, testId }) {
  const { businesses: list, businessesLoaded, selectBusiness } = useBusiness() || {};
  const businesses = Array.isArray(list) ? list : [];
  return (
    <div className="max-w-2xl mx-auto py-6 sm:py-10 space-y-4" data-testid={testId || 'choose-business'}>
      <div className="text-center space-y-1">
        <Building2 className="h-10 w-10 mx-auto text-zinc-300" />
        <h1 className="text-xl font-heading font-semibold text-zinc-950">{title}</h1>
        <p className="text-sm text-zinc-500">{purpose || 'Choose a restaurant.'}</p>
      </div>
      <div className="bg-white border border-zinc-200 rounded-lg divide-y divide-zinc-100 shadow-sm overflow-hidden">
        {!businessesLoaded && <p className="p-4 text-sm text-zinc-500">Loading restaurants…</p>}
        {businessesLoaded && businesses.length === 0 && <p className="p-4 text-sm text-zinc-500">No restaurants yet. Add one with “Add a restaurant”.</p>}
        {businesses.map(business => (
          <button key={business.id} type="button" onClick={() => selectBusiness?.(business)}
            className="w-full flex items-center justify-between gap-3 px-4 py-3 min-h-[52px] text-left hover:bg-zinc-50 focus:bg-zinc-50 focus:outline-none">
            <span className="min-w-0">
              <span className="block text-sm font-medium text-zinc-900 truncate">{business.name}</span>
              <span className="block text-xs text-zinc-500 capitalize">{planLabel(business.plan)} · {business.status}</span>
            </span>
            <ChevronRight className="h-4 w-4 text-zinc-400 shrink-0" />
          </button>
        ))}
      </div>
    </div>
  );
}
