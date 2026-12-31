import { useEffect, useState } from 'react';
import { ChevronDown, LoaderCircle, PackageSearch, Power, SlidersHorizontal } from 'lucide-react';
import { Link, useMatch } from 'react-router-dom';
import { useApp } from '@/state/app';
import type { EngineState } from '@/types';
import { describeMemory, modelName } from '@/utils/format';
import { ModelList } from './ModelList';
import { ModelSettings } from './ModelSettings';
import { useClosing } from './useClosing';

function label(engine: EngineState | null, model: string | null): string {
  if (engine?.status === 'installing') {
    const percent = engine.total ? Math.round((engine.received / engine.total) * 100) : 0;
    return `Setting up the engine, ${percent}%`;
  }
  if (engine?.status === 'loading' && engine.model) return `Loading ${modelName(engine.model)}`;
  return model ? modelName(model) : 'Choose a model';
}

export function ModelPicker() {
  const { engine, modelOf, chooseModel, unloadModel } = useApp();
  const chatId = Number(useMatch('/chat/:chatId')?.params.chatId) || null;
  const model = modelOf(chatId);
  const loaded = engine?.status === 'ready' && engine.model === model;
  const [open, setOpen] = useState(false);
  const [adjusting, setAdjusting] = useState<string | null>(null);
  const root = useClosing(open, () => setOpen(false));
  const busy = engine?.status === 'installing' || engine?.status === 'loading';

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (!(event.ctrlKey || event.metaKey) || event.shiftKey || event.key.toLowerCase() !== 'm') return;
      event.preventDefault();
      if (!document.querySelector('dialog[open]')) setOpen((shown) => !shown);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  return (
    <div ref={root} className="relative min-w-0">
      <button
        className="flex max-w-full items-center gap-2 rounded-lg px-3 py-1.5 text-sm font-medium hover:bg-hover"
        aria-expanded={open}
        title="Change the model (Ctrl + M)"
        onClick={() => setOpen(!open)}
      >
        {busy && <LoaderCircle className="size-4 shrink-0 animate-spin" />}
        {loaded && <span className="size-2 shrink-0 rounded-full bg-good" />}
        <span className="truncate">{label(engine, model)}</span>
        <ChevronDown className="size-4 shrink-0 text-muted" />
      </button>
      {open && (
        <div className="menu absolute left-0 z-20 mt-1 w-96 max-w-[90vw]">
          <ModelList
            disabled={busy}
            chosen={model}
            onChoose={(id) => {
              setOpen(false);
              // A failure shows in the engine's state, below the picker.
              chooseModel(chatId, id).catch(() => undefined);
            }}
          />
          {model && !loaded && !busy && (
            <p className="mt-1 border-t px-3 pt-2 text-xs text-muted">
              {modelName(model)} loads when you send a message.
            </p>
          )}
          {loaded && engine.memory && (
            <p className="mt-1 border-t px-3 pt-2 text-xs text-muted">
              In use: {describeMemory(engine.memory.gpu, engine.memory.ram)}
              {engine.memory.layers > 0 &&
                `, with ${engine.memory.gpu_layers} of ${engine.memory.layers} layers on the graphics card`}
            </p>
          )}
          {loaded && engine.unused_gpu && (
            <p className="px-3 pt-1 text-xs text-warn">
              This model runs on your processor, not on your graphics card, so replies are slower.{' '}
              {engine.problem}
            </p>
          )}
          {loaded && engine.chat_format === false && (
            <p className="px-3 pt-1 text-xs text-warn">
              This model's file doesn't say how to format a chat, so the app uses a common way. If
              replies look odd, download a newer version of it.
            </p>
          )}
          <div className="mt-1 flex items-center justify-between border-t px-1 pt-1.5">
            <Link className="btn text-accent hover:bg-hover" to="/discover" onClick={() => setOpen(false)}>
              <PackageSearch className="size-4" /> Find models
            </Link>
            {model && !busy && (
              <button
                className="btn ml-auto text-muted hover:bg-hover"
                onClick={() => {
                  setOpen(false);
                  setAdjusting(model);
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
