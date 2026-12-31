import { useId, useState, type ReactNode } from 'react';
import { Info as Icon } from 'lucide-react';

/**
 * A small button that explains something. Put it in a row with `flex flex-wrap items-center`:
 * the text opens on a line of its own below the row, so nothing can cut it off.
 */
export function Info({ label, children }: { label: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <>
      <button
        type="button"
        className="inline-flex size-6 shrink-0 items-center justify-center rounded-full text-muted hover:bg-hover hover:text-text"
        aria-label={`About ${label}`}
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => setOpen(!open)}
        onKeyDown={(event) => {
          if (event.key !== 'Escape' || !open) return;
          // Or it would also close the dialog around it, or stop a reply.
          event.preventDefault();
          event.stopPropagation();
          setOpen(false);
        }}
      >
        <Icon className="size-4" aria-hidden />
      </button>
      {open && (
        <div id={id} className="order-last basis-full space-y-1 pb-1 text-xs text-muted">
          {children}
        </div>
      )}
    </>
  );
}
