import { displayValue, mergeRupees } from '@/lib/posOperations';

// Money total for a list of POS records. Amounts the POS sent without a currency are counted as rupees.
export default function RecordValueSummary({ summary, label }) {
  const currencies = mergeRupees(summary?.amount_by_currency || []);
  const value = summary?.invalid_amounts ? 'Unavailable'
    : !summary?.total ? 'No recorded amounts'
    : currencies.length > 1 ? 'Multiple currencies'
    : displayValue(currencies[0]?.amount ?? summary.amount_total, 'money', currencies[0]?.currency);
  return <>
    <p className="text-xs font-semibold uppercase tracking-widest text-zinc-400">{label}</p>
    <p className="text-2xl font-semibold text-zinc-900 mt-1 break-words">{value}</p>
    {currencies.length > 1 && currencies.map(row => <p key={row.currency} className="mt-1 text-sm text-zinc-500">{displayValue(row.amount, 'money', row.currency)}</p>)}
    {Boolean(summary?.invalid_amounts) && <p role="alert" className="text-xs text-red-600">Some amounts from the POS are not valid numbers, so no total is shown.</p>}
  </>;
}
