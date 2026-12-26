import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';

export const EMPTY_SHOP_DETAILS = { phone: '', address: '', gst_scheme: '', gst: '', fssai: '', legal_name: '' };
const GSTIN = /^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$/;
const selectClass = 'flex h-9 w-full rounded-md border border-zinc-200 bg-white px-3 text-sm';

export const shopDetailsFrom = profile => ({
  phone: profile?.phone || '', address: profile?.address || '', gst_scheme: profile?.gstScheme || '', gst: profile?.gst || '',
  fssai: profile?.fssai || '', legal_name: profile?.legalName || '',
});

// The same checks the server makes, so the mistake is shown beside the field before anything is sent.
export function shopDetailsProblem(details) {
  const gst = (details.gst || '').replace(/\s+/g, '').toUpperCase();
  const fssai = (details.fssai || '').replace(/\s+/g, '');
  const phone = (details.phone || '').trim();
  if (phone && phone.replace(/\D/g, '').length < 7) return 'Enter a full phone number';
  if (gst && !GSTIN.test(gst)) return 'The GSTIN has 15 characters, exactly as on the GST certificate';
  if (gst && details.gst_scheme === 'unregistered') return 'A business not registered for GST has no GSTIN';
  if (fssai && !/^\d{14}$/.test(fssai)) return 'The FSSAI licence number has 14 digits';
  return '';
}

export const filledShopDetails = details => Object.fromEntries(Object.entries(details).filter(([, value]) => String(value || '').trim()));

export default function ShopDetailsFields({ value, onChange, idPrefix = 'shop' }) {
  const set = key => event => onChange({ ...value, [key]: event.target.value });
  const problem = shopDetailsProblem(value);
  return (
    <div className="space-y-4" data-testid="shop-details-fields">
      <div className="grid gap-4 sm:grid-cols-2">
        <div className="space-y-1.5"><Label htmlFor={`${idPrefix}-phone`}>Shop phone number</Label><Input id={`${idPrefix}-phone`} inputMode="tel" value={value.phone} maxLength={40} onChange={set('phone')} placeholder="e.g. 98765 43210" /></div>
        <div className="space-y-1.5"><Label htmlFor={`${idPrefix}-legal`}>Registered business name</Label><Input id={`${idPrefix}-legal`} value={value.legal_name} maxLength={160} onChange={set('legal_name')} placeholder="As on the GST or FSSAI certificate" /></div>
      </div>
      <div className="space-y-1.5"><Label htmlFor={`${idPrefix}-address`}>Shop address</Label><Input id={`${idPrefix}-address`} value={value.address} maxLength={1000} onChange={set('address')} placeholder="Door number, street, area, city, PIN code" /></div>
      <div className="grid gap-4 sm:grid-cols-3">
        <div className="space-y-1.5">
          <Label htmlFor={`${idPrefix}-scheme`}>GST registration</Label>
          <select id={`${idPrefix}-scheme`} className={selectClass} value={value.gst_scheme} onChange={set('gst_scheme')}>
            <option value="">Not sure yet</option>
            <option value="regular">Regular GST</option>
            <option value="composition">Composition scheme</option>
            <option value="unregistered">Not registered for GST</option>
          </select>
        </div>
        <div className="space-y-1.5"><Label htmlFor={`${idPrefix}-gst`}>GSTIN</Label><Input id={`${idPrefix}-gst`} value={value.gst} maxLength={20} disabled={value.gst_scheme === 'unregistered'} onChange={set('gst')} placeholder="15 characters" /></div>
        <div className="space-y-1.5"><Label htmlFor={`${idPrefix}-fssai`}>FSSAI licence number</Label><Input id={`${idPrefix}-fssai`} inputMode="numeric" value={value.fssai} maxLength={20} onChange={set('fssai')} placeholder="14 digits" /></div>
      </div>
      {problem && <p role="alert" className="text-sm text-amber-800" data-testid="shop-details-problem">{problem}</p>}
    </div>
  );
}
