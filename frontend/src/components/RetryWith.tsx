import { useState } from 'react';
import { ArrowLeftRight } from 'lucide-react';
import clsx from 'clsx';
import { ModelList } from './ModelList';
import { useClosing } from './useClosing';

// The list, its search field and the bar at the top of the window, in pixels.
const MENU_HEIGHT = 420;

/** Write the last reply again with another model. The first one stays as a version. */
export function RetryWith({ busy, onChoose }: { busy: boolean; onChoose: (model: string) => void }) {
  const [open, setOpen] = useState(false);
  const [below, setBelow] = useState(false);
  const root = useClosing(open, () => setOpen(false));
  return (
    <div ref={root} className="relative">
      <button
        className="btn-icon"
        aria-label="Try another model"
        title="Try another model"
        aria-expanded={open}
        disabled={busy}
        onClick={(event) => {
          // The top of a short chat has no room above it.
          setBelow(event.currentTarget.getBoundingClientRect().top < MENU_HEIGHT);
          setOpen(!open);
        }}
      >
        <ArrowLeftRight className="size-4" />
      </button>
      {open && (
        <div className={clsx('menu absolute left-0 z-20 w-80 max-w-[80vw]', below ? 'top-full mt-1' : 'bottom-full mb-1')}>
          <ModelList
            disabled={busy}
            onChoose={(model) => {
              setOpen(false);
              onChoose(model);
            }}
          />
        </div>
      )}
    </div>
  );
}
