import { Check } from 'lucide-react';

// A numbered progress line for multi-step tasks. Finished steps can be revisited when onSelect is given.
export default function Stepper({ steps, current, onSelect }) {
  return (
    <ol className="flex flex-wrap items-center gap-2 text-sm" aria-label="Progress">
      {steps.map((label, index) => {
        const done = index < current;
        const active = index === current;
        const clickable = done && onSelect;
        return (
          <li key={label} className="flex items-center gap-2">
            <button
              type="button"
              disabled={!clickable}
              onClick={() => clickable && onSelect(index)}
              aria-current={active ? 'step' : undefined}
              className={`flex min-h-[36px] items-center gap-2 rounded-full px-3 py-1.5 transition-colors ${
                active ? 'bg-blue-600 text-white' : done ? 'bg-emerald-50 text-emerald-700 hover:bg-emerald-100' : 'bg-zinc-100 text-zinc-500'
              } ${clickable ? 'cursor-pointer' : 'cursor-default'}`}
            >
              <span className={`flex h-5 w-5 items-center justify-center rounded-full text-xs font-semibold ${active ? 'bg-white/20' : done ? 'bg-emerald-600 text-white' : 'bg-white text-zinc-500'}`}>
                {done ? <Check className="h-3 w-3" /> : index + 1}
              </span>
              {label}
            </button>
            {index < steps.length - 1 && <span className="h-px w-4 bg-zinc-300" aria-hidden="true" />}
          </li>
        );
      })}
    </ol>
  );
}
