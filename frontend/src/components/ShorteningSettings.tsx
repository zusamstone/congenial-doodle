import { useState } from 'react';
import type { Settings } from '@/types';
import { describeContext } from '@/utils/format';

interface Props {
  settings: Settings;
  save: (changes: Partial<Settings>) => Promise<void>;
}

const MIN_TOKENS = 512;
const MAX_TOKENS = 1048576;

/** When long chats are shortened, and how the model is asked to do it. */
export function ShorteningSettings({ settings, save }: Props) {
  const [share, setShare] = useState(settings.compact_share);
  const [prompt, setPrompt] = useState(settings.compact_prompt || settings.default_compact_prompt);
  const [outOfRange, setOutOfRange] = useState(false);
  const byTokens = settings.compact_tokens !== null;
  const own = prompt.trim() !== settings.default_compact_prompt;
  const savePrompt = (text: string) => {
    const next = text.trim() === settings.default_compact_prompt ? '' : text.trim();
    if (next !== settings.compact_prompt) void save({ compact_prompt: next });
  };
  return (
    <section className="space-y-3">
      <div className="space-y-1.5">
        <label className="flex items-center justify-between gap-6 text-sm font-medium">
          Shorten long chats automatically
          <input
            type="checkbox"
            className="switch"
            checked={settings.compact}
            onChange={(event) => void save({ compact: event.target.checked })}
          />
        </label>
        <p className="text-xs text-muted">
          When a chat gets long, the model writes a summary of the older messages and works from
          that. Your messages stay in the chat. When this is off, the model forgets the oldest
          messages instead.
        </p>
      </div>
      {settings.compact && (
        <div className="space-y-4 border-l-2 pl-4">
          <div className="space-y-1.5">
            <label className="block space-y-1.5">
              <span className="block text-sm font-medium">Shorten when a chat reaches</span>
              <select
                className="field"
                value={byTokens ? 'tokens' : 'share'}
                onChange={(event) =>
                  void save({
                    compact_tokens:
                      event.target.value === 'tokens'
                        ? Math.max(MIN_TOKENS, Math.round(settings.context * share))
                        : null,
                  })
                }
              >
                <option value="share">A share of the conversation length</option>
                <option value="tokens">A number of tokens</option>
              </select>
            </label>
            {byTokens ? (
              <input
                key={settings.compact_tokens}
                type="number"
                className="field"
                aria-label="Number of tokens"
                aria-invalid={outOfRange}
                aria-describedby={outOfRange ? 'tokens-problem' : undefined}
                min={MIN_TOKENS}
                max={MAX_TOKENS}
                defaultValue={settings.compact_tokens ?? undefined}
                onBlur={(event) => {
                  const tokens = Math.round(Number(event.target.value));
                  const wrong = !(tokens >= MIN_TOKENS && tokens <= MAX_TOKENS);
                  setOutOfRange(wrong);
                  if (!wrong && tokens !== settings.compact_tokens) void save({ compact_tokens: tokens });
                }}
              />
            ) : (
              <label className="flex items-center gap-3 text-sm">
                <input
                  type="range"
                  className="w-full accent-accent"
                  aria-label="Share of the conversation length"
                  min={0.3}
                  max={0.95}
                  step={0.05}
                  value={share}
                  onChange={(event) => setShare(Number(event.target.value))}
                  onPointerUp={() => void save({ compact_share: share })}
                  onKeyUp={() => void save({ compact_share: share })}
                />
                <span className="w-10 text-right">{Math.round(share * 100)}%</span>
              </label>
            )}
            {byTokens && outOfRange && (
              <p id="tokens-problem" role="alert" className="text-xs text-bad">
                Enter a number from {MIN_TOKENS.toLocaleString('en')} to{' '}
                {MAX_TOKENS.toLocaleString('en')}. Until then,{' '}
                {settings.compact_tokens?.toLocaleString('en')} is used.
              </p>
            )}
            <p className="text-xs text-muted">
              {byTokens && settings.compact_tokens
                ? `That is ${describeContext(settings.compact_tokens)}. A model with a shorter conversation length shortens sooner.`
                : 'Lower keeps replies quick and leaves more room. Higher keeps more of the chat word for word.'}
            </p>
          </div>
          <label className="block space-y-1.5">
            <span className="block text-sm font-medium">How to summarize</span>
            <textarea
              className="field min-h-36"
              maxLength={10000}
              value={prompt}
              onChange={(event) => setPrompt(event.target.value)}
              onBlur={() => savePrompt(prompt)}
            />
            <span className="block text-xs text-muted">
              What the model is told when it writes the summary. The messages and a limit on its
              length are added to this.
            </span>
          </label>
          {own && (
            <button
              className="btn-plain"
              onClick={() => {
                setPrompt(settings.default_compact_prompt);
                savePrompt(settings.default_compact_prompt);
              }}
            >
              Reset to the original
            </button>
          )}
        </div>
      )}
    </section>
  );
}
