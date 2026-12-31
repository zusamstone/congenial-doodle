import { useEffect, useRef, useState, type KeyboardEvent } from 'react';
import { Check } from 'lucide-react';
import { useApp } from '@/state/app';
import { formatSize } from '@/utils/format';
import { recentFirst } from '@/utils/recentModels';
import { FitBadge } from './FitBadge';

/** Choose one of the models on this PC, by mouse or by typing part of its name. */
export function ModelList({ disabled, chosen, onChoose }: {
  disabled: boolean;
  /** Gets a check mark. The loaded one if left out. */
  chosen?: string | null;
  onChoose: (id: string) => void;
}) {
  const { engine, models } = useApp();
  const [text, setText] = useState('');
  const root = useRef<HTMLDivElement>(null);
  const words = text.toLowerCase().split(/\s+/).filter(Boolean);
  const [ordered] = useState(() => recentFirst(models).map((model) => model.id));
  const names = models.map((model) => model.name);
  const place = (id: string) => (ordered.includes(id) ? ordered.indexOf(id) : ordered.length);
  const shown = models
    .filter((model) => words.every((word) => model.id.toLowerCase().includes(word)))
    .sort((a, b) => place(a.id) - place(b.id));

  // Not while the model is changing, because a disabled field can't take the focus.
  useEffect(() => root.current?.querySelector('input')?.focus(), []);

  const move = (event: KeyboardEvent) => {
    if (event.key === 'Enter' && event.target instanceof HTMLInputElement) {
      event.preventDefault();
      if (shown[0] && text.trim() && !disabled) onChoose(shown[0].id);
      return;
    }
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
    event.preventDefault();
    const stops = [...(root.current?.querySelectorAll<HTMLElement>('input, button:enabled') ?? [])];
    const next = stops.indexOf(document.activeElement as HTMLElement) + (event.key === 'ArrowDown' ? 1 : -1);
    stops[Math.min(Math.max(next, 0), stops.length - 1)]?.focus();
  };

  if (models.length === 0) {
    return <p className="px-3 py-2 text-sm text-muted">You haven't downloaded a model yet.</p>;
  }
  return (
    <div ref={root} onKeyDown={move}>
      <input
        className="field mb-1"
        aria-label="Find one of your models"
        placeholder="Find one of your models"
        value={text}
        onChange={(event) => setText(event.target.value)}
      />
      <div className="max-h-72 overflow-y-auto">
        {shown.length === 0 && <p className="px-3 py-2 text-sm text-muted">None of your models has that name.</p>}
        {shown.map((model) => (
          <button
            key={model.id}
            disabled={disabled}
            className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm enabled:hover:bg-hover disabled:opacity-60"
            onClick={() => onChoose(model.id)}
          >
            <span className="min-w-0 flex-1">
              <span className="block truncate">{model.name}</span>
              <span className="text-xs text-muted">
                {model.outside ? `In ${model.outside}` : formatSize(model.size)}
                {model.from_lm_studio
                  ? ', from LM Studio'
                  : model.folder && names.filter((name) => name === model.name).length > 1 && `, in ${model.folder}`}
              </span>
            </span>
            {(chosen ?? engine?.model) === model.id ? (
              <Check className="size-4 text-accent" aria-label="In use" />
            ) : (
              !model.outside && <FitBadge model={model} />
            )}
          </button>
        ))}
      </div>
    </div>
  );
}
