import { useEffect, useRef } from 'react';

/** Closes a menu when the person presses Escape or clicks beside it. */
export function useClosing(open: boolean, close: () => void) {
  const root = useRef<HTMLDivElement>(null);
  const latest = useRef(close);
  useEffect(() => {
    latest.current = close;
  });
  useEffect(() => {
    if (!open) return;
    const onEvent = (event: Event) => {
      if (event instanceof KeyboardEvent) {
        if (event.key !== 'Escape') return;
        event.preventDefault(); // Else it also stops the reply
        root.current?.querySelector('button')?.focus();
      } else if (root.current?.contains(event.target as Node)) return;
      latest.current();
    };
    document.addEventListener('mousedown', onEvent);
    document.addEventListener('keydown', onEvent);
    return () => {
      document.removeEventListener('mousedown', onEvent);
      document.removeEventListener('keydown', onEvent);
    };
  }, [open]);
  return root;
}
