import { useState } from 'react';
import { PanelLeft } from 'lucide-react';
import { Outlet } from 'react-router-dom';
import { useApp } from '@/state/app';
import { ModelPicker } from './ModelPicker';
import { Sidebar } from './Sidebar';

export function Layout() {
  const { offline } = useApp();
  const [open, setOpen] = useState(() => window.innerWidth >= 768);
  return (
    <div className="flex h-dvh overflow-hidden">
      {open && <Sidebar onClose={() => setOpen(false)} />}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-12 shrink-0 items-center gap-2 px-3">
          {!open && (
            <button className="btn-icon" onClick={() => setOpen(true)} aria-label="Show sidebar">
              <PanelLeft className="size-4" />
            </button>
          )}
          <ModelPicker />
        </header>
        {offline && (
          <p role="alert" className="bg-bad/15 px-4 py-2 text-sm text-bad">
            Congenial Doodle stopped working. Close it and open it again.
          </p>
        )}
        <main className="min-h-0 flex-1">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
