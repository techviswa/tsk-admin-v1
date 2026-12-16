import { useEffect, useState } from 'react';
import api from '@/lib/api';

// Loads an extra report for one POS area (payments, kitchen, reports) when `enabled`.
// The result belongs to `scope`: once the filters change, the old result is no longer returned.
export default function usePosAdminReport(enabled, path, { business_id, outlet_id, date_from, date_to }, scope) {
  const [snapshot, setSnapshot] = useState(null);
  useEffect(() => {
    let active = true;
    if (!enabled) {
      setSnapshot(null);
      return undefined;
    }
    async function load() {
      try {
        const params = { business_id: business_id || undefined, outlet_id: outlet_id || undefined, date_from: date_from || undefined, date_to: date_to || undefined };
        const { data: result } = await api.get(path, { params });
        if (active) setSnapshot({ scope, value: result });
      } catch {
        if (active) setSnapshot(null);
      }
    }
    load();
    return () => { active = false; };
  }, [enabled, path, business_id, outlet_id, date_from, date_to, scope]);
  return snapshot?.scope === scope ? snapshot.value : null;
}
