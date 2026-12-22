import { useEffect, useRef, useState } from 'react';
import { Check, ChevronDown, LoaderCircle, PackageSearch, Power, SlidersHorizontal } from 'lucide-react';
import { Link } from 'react-router-dom';
import { useApp } from '@/state/app';
import type { EngineState } from '@/types';
import { describeMemory, formatSize, modelName } from '@/utils/format';
import { FitBadge } from './FitBadge';
import { ModelSettings } from './ModelSettings';

function label(engine: EngineState | null): string {
  if (engine?.status === 'installing') {
    const percent = engine.total ? Math.round((engine.received / engine.total) * 100) : 0;
    return `Setting up the engine, ${percent}%`;
  }
  if (engine?.model) {
    const name = modelName(engine.model);
    return engine.status === 'loading' ? `Loading ${name}` : name;
  }
  return 'Choose a model';
}

export function ModelPicker() {
  const { engine, models, loadModel, unloadModel } = useApp();
  const [open, setOpen] = useState(false);
  const [adjusting, setAdjusting] = useState<string | null>(null);
  const root = useRef<HTMLDivElement>(null);
  const busy = engine?.status === 'installing' || engine?.status === 'loading';

  useEffect(() => {
    if (!open) return;
    const close = (event: Event) => {
      if (event instanceof KeyboardEvent) {
        if (event.key !== 'Escape') return;
        event.preventDefault(); // Else it also stops the reply
        root.current?.querySelector('button')?.focus();
      } else if (root.current?.contains(event.target as Node)) return;
      setOpen(false);
    };
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', close);
    return () => {
      document.removeEventListener('mousedown', close);
      document.removeEventListener('keydown', close);
    };
  }, [open]);

  return (
    <div ref={root} className="relative min-w-0">
      <button
        className="flex max-w-full items-center gap-2 rounded-lg px-3 py-1.5 text-sm font-medium hover:bg-hover"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        {busy && <LoaderCircle className="size-4 shrink-0 animate-spin" />}
        {engine?.status === 'ready' && <span className="size-2 shrink-0 rounded-full bg-good" />}
        <span className="truncate">{label(engine)}</span>
        <ChevronDown className="size-4 shrink-0 text-muted" />
      </button>
      {open && (
        <div className="menu absolute left-0 z-20 mt-1 w-96 max-w-[90vw]">
          <div className="max-h-80 overflow-y-auto">
            {models.length === 0 && (
              <p className="px-3 py-2 text-sm text-muted">You haven't downloaded a model yet.</p>
            )}
            {models.map((model) => (
              <button
                key={model.id}
                disabled={busy}
                className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm enabled:hover:bg-hover disabled:opacity-60"
                onClick={() => {
                  setOpen(false);
                  // A failure shows in the engine's state, below the picker.
                  loadModel(model.id).catch(() => undefined);
                }}
              >
                <span className="min-w-0 flex-1">
                  <span className="block truncate">{model.name}</span>
                  <span className="text-xs text-muted">{formatSize(model.size)}</span>
                </span>
                {engine?.model === model.id ? (
                  <Check className="size-4 text-accent" aria-label="Loaded" />
                ) : (
                  <FitBadge model={model} />
                )}
              </button>
            ))}
          </div>
          {engine?.status === 'ready' && engine.memory && (
            <p className="mt-1 border-t px-3 pt-2 text-xs text-muted">
              In use: {describeMemory(engine.memory.gpu, engine.memory.ram)}
              {engine.memory.layers > 0 &&
                `, with ${engine.memory.gpu_layers} of ${engine.memory.layers} layers on the graphics card`}
            </p>
          )}
          {engine?.status === 'ready' && engine.unused_gpu && (
            <p className="px-3 pt-1 text-xs text-warn">
              This model runs on your processor, not on your graphics card, so replies are slower.{' '}
              {engine.problem}
            </p>
          )}
          <div className="mt-1 flex items-center justify-between border-t px-1 pt-1.5">
            <Link className="btn text-accent hover:bg-hover" to="/discover" onClick={() => setOpen(false)}>
              <PackageSearch className="size-4" /> Find models
            </Link>
            {engine?.status === 'ready' && (
              <button
                className="btn ml-auto text-muted hover:bg-hover"
                onClick={() => {
                  setOpen(false);
                  setAdjusting(engine.model);
                }}
              >
                <SlidersHorizontal className="size-4" /> Settings
              </button>
            )}
            {engine?.status === 'ready' && (
              <button
                className="btn text-muted hover:bg-hover"
                onClick={() => {
                  setOpen(false);
                  unloadModel().catch(() => undefined);
                }}
              >
                <Power className="size-4" /> Unload
              </button>
            )}
          </div>
        </div>
      )}
      {adjusting && <ModelSettings id={adjusting} onClose={() => setAdjusting(null)} />}
      {!open && engine?.status === 'error' && engine.error && (
        <p role="alert" className="absolute left-3 z-10 mt-1 w-96 max-w-[80vw] rounded-lg border bg-raised p-3 text-sm text-bad shadow">
          {engine.error}
        </p>
      )}
    </div>
  );
}
