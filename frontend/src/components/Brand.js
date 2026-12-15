// The Taskoora mark: a rounded "T" tile with the wordmark. Used in the header, the mobile menu and sign-in.
export function BrandMark({ size = 28, className = '' }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" role="img" aria-label="Taskoora" className={className}>
      <defs>
        <linearGradient id="taskoora-tile" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0%" stopColor="#3b82f6" />
          <stop offset="100%" stopColor="#1d4ed8" />
        </linearGradient>
      </defs>
      <rect width="32" height="32" rx="8" fill="url(#taskoora-tile)" />
      <path d="M9 10.5h14M16 10.5v12" stroke="#fff" strokeWidth="3.2" strokeLinecap="round" />
      <circle cx="23" cy="22.5" r="2.2" fill="#93c5fd" />
    </svg>
  );
}

export default function Brand({ size = 28, subtitle = 'Admin', className = '' }) {
  return (
    <span className={`flex items-center gap-2 ${className}`}>
      <BrandMark size={size} />
      <span className="font-heading font-semibold text-zinc-900 tracking-tight">Taskoora</span>
      {subtitle && <span className="rounded bg-blue-50 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-blue-700">{subtitle}</span>}
    </span>
  );
}
