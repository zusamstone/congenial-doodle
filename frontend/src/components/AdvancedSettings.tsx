import { useState } from 'react';
import { ChevronRight } from 'lucide-react';
import type { ModelChoices, ModelSettingsInfo } from '@/types';

interface Props {
  choices: ModelChoices;
  defaults: ModelSettingsInfo['defaults'];
  /** Whether the model has experts that the graphics card could keep. */
  hasExperts?: boolean;
  recommended: NonNullable<ModelSettingsInfo['recommended']>;
  change: (changes: Partial<ModelChoices>) => void;
}

type NumberName = 'max_tokens' | 'top_p' | 'top_k' | 'min_p' | 'repeat_penalty' | 'seed';

/** Everything most people never need, folded away. An empty field is decided for them. */
export function AdvancedSettings({ choices, defaults, recommended, hasExperts, change }: Props) {
  /** What applies while a field is empty. */
  const usual = (name: 'top_p' | 'top_k' | 'min_p' | 'repeat_penalty', otherwise: string) =>
    recommended[name] === undefined ? otherwise : `${recommended[name]}, recommended by the model's maker`;

  // One stop text per line. Kept as typed, so that a new line doesn't disappear.
  const [stop, setStop] = useState((choices.stop ?? []).join('\n'));
  const shownStop = choices.stop === null && !stop.trim() ? '' : stop;

  const number = (
    name: NumberName, title: string, hint: string, usual: string,
    limits: { min: number; max: number; step: number },
  ) => (
    <label className="block space-y-1">
      <span className="block text-sm font-medium">{title}</span>
      <input
        type="number"
        className="field"
        aria-label={title}
        placeholder={usual}
        {...limits}
        value={choices[name] ?? ''}
        onChange={(event) =>
          change({ [name]: event.target.value === '' ? null : Number(event.target.value) })
        }
      />
      <span className="block text-xs text-muted">{hint}</span>
    </label>
  );

  return (
    <details className="group">
      <summary className="flex cursor-pointer list-none items-center gap-1 text-sm font-medium select-none">
        <ChevronRight className="size-4 transition-transform group-open:rotate-90" />
        Advanced
      </summary>
      <div className="mt-3 space-y-4 border-l-2 pl-4">
        <label className="block space-y-1">
          <span className="flex items-center gap-2 text-sm font-medium">
            <input
              type="checkbox"
              className="size-4 accent-accent"
              checked={choices.small_cache ?? false}
              onChange={(event) => change({ small_cache: event.target.checked || null })}
            />
            Use half the memory for the conversation (experimental)
          </span>
          <span className="block text-xs text-muted">
            Stores what the model remembers of a chat less precisely. That leaves room for a longer
            conversation or more layers on the graphics card. Answers can get slightly worse, and a
            few models don't load with it.
          </span>
        </label>
        {hasExperts && (
          <label className="block space-y-1">
            <span className="flex items-center gap-2 text-sm font-medium">
              <input
                type="checkbox"
                className="size-4 accent-accent"
                checked={choices.expert_cache ?? false}
                onChange={(event) => change({ expert_cache: event.target.checked || null })}
              />
              Keep the busiest experts on the graphics card (experimental)
            </span>
            <span className="block text-xs text-muted">
              This model is made of many small experts, and each word uses a few. The engine
              then keeps the ones that are asked for most on the card, in the memory that is
              left. Replies can get faster. The engine must be recent, or nothing changes. Turn
              it off if the model stops loading or gets slower.
            </span>
          </label>
        )}
        {number('max_tokens', 'Longest reply', 'In tokens. A token is about three quarters of a word. Thinking counts too.', 'No limit', { min: 16, max: 1048576, step: 1 })}
        {number('top_p', 'Top P', 'Only picks from the likeliest words that together reach this chance. Lower is safer.', usual('top_p', `${defaults.top_p}`), { min: 0.01, max: 1, step: 0.01 })}
        {number('top_k', 'Top K', 'Only picks from this many of the likeliest words. 0 turns it off.', usual('top_k', 'Decided by the engine'), { min: 0, max: 1000, step: 1 })}
        {number('min_p', 'Min P', 'Leaves out words that are this much less likely than the best one.', usual('min_p', 'Decided by the engine'), { min: 0, max: 1, step: 0.01 })}
        {number('repeat_penalty', 'Repeat penalty', 'Above 1 makes the model repeat itself less. Try 1.1 when it goes in circles.', usual('repeat_penalty', 'Decided by the engine'), { min: 0.5, max: 2, step: 0.05 })}
        {number('seed', 'Seed', 'The same number gives the same answer to the same question. Empty gives a new one each time.', 'Random', { min: 0, max: 4294967294, step: 1 })}
        <label className="block space-y-1">
          <span className="block text-sm font-medium">Stop at</span>
          <textarea
            className="field min-h-16"
            aria-label="Stop at"
            value={shownStop}
            onChange={(event) => {
              setStop(event.target.value);
              const lines = event.target.value.split('\n').filter((line) => line.trim());
              change({ stop: lines.length > 0 ? lines : null });
            }}
          />
          <span className="block text-xs text-muted">
            The reply ends when the model writes one of these texts. One per line.
          </span>
        </label>
      </div>
    </details>
  );
}
