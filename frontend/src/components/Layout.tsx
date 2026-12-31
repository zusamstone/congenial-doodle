import { useEffect, useState } from 'react';
import { flushSync } from 'react-dom';
import { PanelLeft } from 'lucide-react';
import { Outlet, useLocation, useNavigate } from 'react-router-dom';
import { useApp } from '@/state/app';
import { CardNote } from './CardNote';
import { ChatActions } from './ChatActions';
import { ModelPicker } from './ModelPicker';
import { Sidebar } from './Sidebar';
import { SEARCH_ID } from './searchId';

export function Layout() {
  const { offline, stop } = useApp();
  const [open, setOpen] = useState(() => window.innerWidth >= 768);
  const navigate = useNavigate();
  const { pathname } = useLocation();

  // On a narrow window the sidebar lies over the page, so it goes away after a choice.
  const [shown, setShown] = useState(pathname);
  if (shown !== pathname) {
    setShown(pathname);
    if (window.innerWidth < 768) setOpen(false);
  }

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const control = event.ctrlKey || event.metaKey;
      if (control && !event.shiftKey && event.key.toLowerCase() === 'k') {
        event.preventDefault();
        // The sidebar has to be there before its search field can take the next key.
        flushSync(() => setOpen(true));
        document.getElementById(SEARCH_ID)?.focus();
      } else if (control && event.shiftKey && event.key.toLowerCase() === 'o') {
        event.preventDefault();
        navigate('/');
      } else if (control && event.key === ',') {
        event.preventDefault();
        navigate('/settings');
      } else if (
        event.key === 'Escape' &&
        !event.defaultPrevented &&
        !document.querySelector('dialog[open]') &&
        !(event.target instanceof Element && event.target.closest('select'))
      ) {
        // Something that Escape closes, such as a menu, prevents the default. An open list can't.
        stop();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [navigate, stop]);

  return (
    <div className="flex h-dvh overflow-hidden">
      {open && (
        <>
          <div className="absolute inset-0 z-20 bg-black/40 md:hidden" onClick={() => setOpen(false)} />
          <Sidebar onClose={() => setOpen(false)} />
        </>
      )}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-12 shrink-0 items-center gap-2 px-3">
          {!open && (
            <button className="btn-icon" onClick={() => setOpen(true)} aria-label="Show sidebar">
              <PanelLeft className="size-4" />
            </button>
          )}
          <ModelPicker />
          <ChatActions />
        </header>
        {offline && (
          <p role="alert" className="bg-bad/15 px-4 py-2 text-sm text-bad">
            Congenial Doodle stopped working. Close it and open it again.
          </p>
        )}
        <CardNote />
        <main className="min-h-0 flex-1">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
