import { useEffect, useRef, useState, type ReactNode } from 'react';
import { TriangleAlert } from 'lucide-react';
import clsx from 'clsx';
import { useApp } from '@/state/app';
import type { ModelChoices, ModelSettingsInfo } from '@/types';
import { api, errorText } from '@/utils/api';
import { describeContext, modelName } from '@/utils/format';
import { AdvancedSettings } from './AdvancedSettings';
import { FitBadge } from './FitBadge';
import { GuessAhead } from './GuessAhead';
import { SettingRow, Slider, SwitchRow, Undo, UpDown } from './SettingControls';
import { SpeedButton, SpeedResult } from './SpeedTest';
import { useDialog } from './useDialog';
import { useSpeedTest } from './useSpeedTest';
import { CREATIVITY } from './WordChoice';

const UNTOUCHED: ModelChoices = {
  context: null, gpu_layers: null, small_cache: null, pictures: null, expert_cache: null, gpu_free: null,
  guess_ahead: null, temperature: null, thinking: null, max_tokens: null, top_p: null, top_k: null,
  min_p: null, repeat_penalty: null, seed: null, stop: null,
};
/** What decides the memory a model takes, so a change is worked out again. */
const MEMORY = ['context', 'gpu_layers', 'small_cache', 'pictures', 'gpu_free', 'guess_ahead'] as const;
/** What only counts from the next time the model loads. */
const LOADING = [...MEMORY, 'expert_cache'] as const;
const LENGTHS: [number, string][] = [
  [300, 'A paragraph or two'], [1000, 'About a page'], [4000, 'Several pages'], [8000, 'About 12 pages'],
];
const ROOM = [1, 2, 3, 4];
const GIB = 1024 ** 3;

const pick = (choices: ModelChoices | null, names: readonly (keyof ModelChoices)[]) =>
  choices && Object.fromEntries(names.map((name) => [name, choices[name] ?? null]));

function creativity(value: number): string {
  if (value <= 0.3) return 'focused';
  return value <= 0.9 ? 'balanced' : 'varied';
}

function Group({ title, when, children }: { title: string; when: string; children: ReactNode }) {
  return (
    <section className="space-y-4 border-t pt-4 first:border-t-0 first:pt-0">
      <div className="flex items-baseline justify-between gap-3">
        <h3 className="text-xs font-semibold text-accent">{title}</h3>
        <span className="text-xs text-muted">{when}</span>
      </div>
      {children}
    </section>
  );
}

function MemoryBar({ title, used, total, over }: { title: string; used: number; total: number; over?: boolean }) {
  const amount = `${(used / GIB).toFixed(1)} of ${Math.round(total / GIB)} GB`;
  return (
    <div className="min-w-0 flex-1 space-y-1 text-xs">
      <div className="flex justify-between gap-2">
        <span>{title}</span>
        <span className="text-muted">{amount}</span>
      </div>
      <div className="h-1.5 overflow-hidden rounded-full bg-hover">
        <div
          className={clsx('h-full rounded-full transition-[width]', over || used > total ? 'bg-bad' : 'bg-accent')}
          style={{ width: `${Math.min(100, (used / total) * 100)}%` }}
        />
      </div>
    </div>
  );
}

export function ModelSettings({ id, onClose }: { id: string; onClose: () => void }) {
  const { engine, loadModel, refreshModels } = useApp();
  const [saved, setSaved] = useState<ModelChoices | null>(null);
  const [info, setInfo] = useState<ModelSettingsInfo | null>(null);
  const [draft, setDraft] = useState<ModelChoices | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [files, setFiles] = useState(0); // Grows when a file for this model arrived
  const previewed = useRef<string | null>(null);
  const dialog = useDialog();
  const query = new URLSearchParams({ model: id }).toString();

  useEffect(() => {
    const controller = new AbortController();
    api
      .get<ModelSettingsInfo>(`/models/settings?${query}`, controller.signal)
      .then((found) => {
        previewed.current = `0${JSON.stringify(pick(found.chosen, MEMORY))}`;
        setInfo(found);
        setSaved(found.chosen);
        setDraft(found.chosen);
      })
      .catch((caught) => !controller.signal.aborted && setError(errorText(caught)));
    return () => controller.abort();
  }, [query]);

  // Work out the memory again shortly after a choice changes.
  const memory = JSON.stringify(pick(draft, MEMORY));
  useEffect(() => {
    const key = `${files}${memory}`;
    if (memory === 'null' || previewed.current === key) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      api
        .post<ModelSettingsInfo>(`/models/settings/preview?${query}`, JSON.parse(memory), controller.signal)
        .then((found) => {
          previewed.current = key;
          setInfo(found);
          setError(null);
        })
        .catch((caught) => !controller.signal.aborted && setError(errorText(caught)));
    }, 120);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [memory, files, query]);

  // Also when it was at the start: after a speed test it loads again with the old settings.
  const [wasLoaded] = useState(engine?.status === 'ready' && engine.model === id);
  const loaded = wasLoaded || (engine?.status === 'ready' && engine.model === id);
  const runs = JSON.stringify(pick(draft, LOADING));
  const needsReload = loaded && runs !== JSON.stringify(pick(saved, LOADING));
  const speed = useSpeedTest(id, draft, runs);

  const save = async () => {
    setSaving(true);
    try {
      await api.put(`/models/settings?${query}`, draft);
      refreshModels().catch(() => undefined);
      onClose();
      // A failure shows in the engine's state, below the model picker.
      if (needsReload) loadModel(id).catch(() => undefined);
    } catch (caught) {
      setError(errorText(caught));
      setSaving(false);
    }
  };

  const body = (settings: ModelSettingsInfo, choices: ModelChoices) => {
    const { estimate, defaults, max_context: most, layers } = settings;
    const change = (changes: Partial<ModelChoices>) => setDraft({ ...choices, ...changes });
    const automatic = layers === null ? 0 : Math.round(estimate.gpu_share * layers);
    const temperature = choices.temperature ?? defaults.temperature;
    const advised = settings.recommended?.temperature;
    // A model can't look back further than it was trained for, whatever the usual setting is.
    const capped = most !== null && defaults.context === most;
    const length = ({ tokens, fit, gpu_share }: { tokens: number; fit?: string; gpu_share?: number }) =>
      [
        `${tokens.toLocaleString('en')} tokens`,
        describeContext(tokens),
        fit === 'too_big' ? 'too big for this PC' : layers !== null && gpu_share !== undefined && `${Math.round(gpu_share * 100)}% on the card`,
        tokens === most && 'the most it was trained for',
      ].filter(Boolean).join(', ');
    const lengths = settings.lengths ?? [];
    const usual = lengths.find((one) => one.tokens === defaults.context) ?? { tokens: defaults.context };
    const gpuTotal = settings.gpu_total ?? 0;
    const free = choices.gpu_free ?? 1;
    const rooms = [...new Set([...ROOM.filter((gb) => gb * GIB < gpuTotal), free])].sort((a, b) => a - b);
    const byHand = choices.gpu_layers !== null;
    const reply = `${choices.max_tokens ?? ''}`;
    return (
      <>
        <Group title="How it answers" when="From your next message">
          <Slider
            title="Creativity"
            value={temperature}
            shown={`${temperature}, ${creativity(temperature)}`}
            min={0}
            max={1.5}
            step={0.1}
            yours={choices.temperature !== null}
            info={CREATIVITY}
            hint="Low for facts and code, high for ideas and stories."
            advice={advised}
            undo={advised === undefined ? `Use the usual ${defaults.temperature}` : "Use the maker's"}
            onChange={(value) => change({ temperature: value })}
          />
          <div className="flex flex-wrap gap-4">
            {(settings.thinks !== false || choices.thinking !== null) && (
              <div className="min-w-44 flex-1 space-y-1">
                <SettingRow
                  title="Thinking"
                  yours={choices.thinking !== null}
                  info="This model can think before it answers. That helps with hard questions, and takes longer."
                />
                <select
                  className="field"
                  aria-label="Thinking"
                  value={choices.thinking ?? ''}
                  onChange={(event) => change({ thinking: (event.target.value || null) as ModelChoices['thinking'] })}
                >
                  <option value="">Let the model decide</option>
                  <option value="off">Off, for quick answers</option>
                  <option value="brief">Brief, up to about a page</option>
                  <option value="long">Longer, up to about 5 pages</option>
                </select>
              </div>
            )}
            <div className="min-w-44 flex-1 space-y-1">
              <SettingRow
                title="Longest reply"
                yours={choices.max_tokens !== null}
                info="A reply stops at this length, also in the middle of a sentence. Thinking counts too."
              />
              <select
                className="field"
                aria-label="Longest reply"
                value={reply}
                onChange={(event) => change({ max_tokens: event.target.value ? Number(event.target.value) : null })}
              >
                <option value="">No limit</option>
                {LENGTHS.map(([tokens, name]) => (
                  <option key={tokens} value={tokens}>
                    {name}
                  </option>
                ))}
                {reply && !LENGTHS.some(([tokens]) => `${tokens}` === reply) && (
                  <option value={reply}>{Number(reply).toLocaleString('en')} tokens</option>
                )}
              </select>
            </div>
          </div>
        </Group>

        <Group title="How it runs on this PC" when="Loads the model again">
          <div className="space-y-1">
            <SettingRow
              title="Conversation length"
              yours={choices.context !== null}
              info={
                <UpDown
                  about="How much of a chat the model can look back on. A longer chat gets shortened with a summary."
                  up="it remembers more, and takes more memory. Less of the model fits on the graphics card then, so replies are slower."
                  down="less memory and faster replies, and chats are shortened sooner."
                />
              }
            >
              {choices.context !== null && (
                <Undo onClick={() => change({ context: null })}>
                  Use {capped ? 'the most,' : 'your usual'} {defaults.context.toLocaleString('en')}
                </Undo>
              )}
            </SettingRow>
            <select
              className="field"
              aria-label="Conversation length"
              value={choices.context ?? ''}
              onChange={(event) => change({ context: event.target.value ? Number(event.target.value) : null })}
            >
              <option value="">
                {length(usual)}
                {capped ? '' : ', your usual'}
              </option>
              {lengths
                .filter((one) => one.tokens !== defaults.context || one.tokens === choices.context)
                .map((one) => (
                  <option key={one.tokens} value={one.tokens}>
                    {length(one)}
                  </option>
                ))}
            </select>
          </div>

          {layers !== null && gpuTotal > 0 && (
            <div className="space-y-1">
              <SettingRow
                title="Leave free on the graphics card"
                yours={(choices.gpu_free ?? null) !== null}
                info={
                  <UpDown
                    about="Room for a game, a picture maker or another program that uses the card at the same time."
                    up="more room for those, and fewer layers of the model on the card, so replies are slower."
                    down="more of the model on the card, so replies are faster."
                  />
                }
              >
                {estimate.experts_in_ram && !byHand
                  ? 'Everything but some experts fits'
                  : `${byHand ? choices.gpu_layers : automatic} of ${layers} layers ${byHand ? 'chosen' : 'fit'}`}
              </SettingRow>
              <div
                role="radiogroup"
                aria-label="Leave free on the graphics card"
                className={clsx('flex divide-x overflow-hidden rounded-lg border', byHand && 'opacity-50')}
              >
                {rooms.map((gb) => (
                  <label
                    key={gb}
                    className={clsx(
                      'flex-1 py-1.5 text-center text-sm has-focus-visible:outline-2 has-focus-visible:-outline-offset-2 has-focus-visible:outline-accent',
                      !byHand && 'cursor-pointer',
                      gb === free ? 'bg-accent font-medium text-on-accent' : !byHand && 'hover:bg-hover',
                    )}
                  >
                    <input
                      type="radio"
                      name="gpu-free"
                      className="sr-only"
                      disabled={byHand}
                      checked={gb === free}
                      onChange={() => change({ gpu_free: gb === 1 ? null : gb })}
                    />
                    {gb} GB
                  </label>
                ))}
              </div>
              {byHand && (
                <p className="text-xs text-muted">
                  You chose the layers yourself in the advanced settings, so this doesn't count now.
                </p>
              )}
            </div>
          )}

          <GuessAhead
            id={id}
            info={settings}
            checked={choices.guess_ahead ?? false}
            onChange={(checked) => change({ guess_ahead: checked || null })}
            onDownloaded={() => setFiles((count) => count + 1)}
          />

          {settings.sees_pictures && (
            <SwitchRow
              title="Let this model see pictures"
              yours={choices.pictures !== null}
              info="The part of the model that sees pictures takes memory, also when you don't use it. Without it, more of the model can fit on the graphics card."
              checked={choices.pictures !== false}
              onChange={(checked) => change({ pictures: checked ? null : false })}
            />
          )}
        </Group>

        <AdvancedSettings info={settings} choices={choices} automatic={automatic} change={change} />

        {settings.chat_format === false && (
          <p className="flex gap-2 text-sm text-warn">
            <TriangleAlert className="mt-0.5 size-4 shrink-0" />
            <span>
              This file doesn't say how to format a chat, so the app uses a common way. If replies
              look odd or never stop, download a newer version of this model.
            </span>
          </p>
        )}
      </>
    );
  };

  const changed = draft ? Object.values(draft).filter((value) => value !== null).length : 0;
  return (
    <dialog
      ref={dialog}
      onCancel={onClose}
      onClick={(event) => event.target === event.currentTarget && onClose()}
      aria-labelledby="model-settings-title"
      className="m-auto w-full max-w-lg overflow-hidden rounded-2xl border bg-raised text-text shadow-xl backdrop:bg-black/50"
    >
      <div className="flex max-h-[90dvh] flex-col">
        <header className="shrink-0 border-b px-5 py-4">
          <div className="flex items-baseline justify-between gap-3">
            <h2 id="model-settings-title" className="font-semibold">
              Model settings
            </h2>
            {changed > 0 && (
              <span className="text-xs text-muted">
                You changed {changed} {changed === 1 ? 'setting' : 'settings'}
              </span>
            )}
          </div>
          <p className="text-sm break-all text-muted">{modelName(id)}</p>
          {info?.path && (
            <p className="truncate text-xs text-muted" title={info.path}>
              {info.path}
            </p>
          )}
        </header>
        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-5 py-4">
          {info && draft ? body(info, draft) : !error && <p className="text-sm text-muted">Loading</p>}
        </div>
        <footer className="shrink-0 space-y-3 border-t bg-panel px-5 py-3">
          {error && (
            <p role="alert" className="text-sm text-bad">
              {error}
            </p>
          )}
          {info && (
            <div className="space-y-2">
              <div className="flex gap-5">
                {!!info.gpu_total && (
                  <MemoryBar title="Graphics card" used={info.estimate.gpu_memory} total={info.gpu_total} over={info.estimate.over_gpu} />
                )}
                {!!info.ram_total && (
                  <MemoryBar title="System memory" used={info.estimate.ram_memory} total={info.ram_total} />
                )}
              </div>
              <div className="flex items-center justify-between gap-3">
                <FitBadge model={info.estimate} />
                <SpeedButton test={speed} />
              </div>
              <SpeedResult test={speed} guessing={draft?.guess_ahead ?? false} />
              {info.warning && (
                <p className="flex gap-2 text-xs text-bad" aria-live="polite">
                  <TriangleAlert className="size-4 shrink-0" />
                  <span>{info.warning}</span>
                </p>
              )}
            </div>
          )}
          <div className="flex flex-wrap items-center justify-end gap-2">
            <button
              className="btn mr-auto -ml-2 px-2 text-accent enabled:hover:bg-hover"
              disabled={changed === 0}
              onClick={() => setDraft(UNTOUCHED)}
            >
              Reset to recommended
            </button>
            <button className="btn-plain" onClick={onClose}>
              Cancel
            </button>
            <button className="btn-primary" disabled={!draft || saving || speed.testing} onClick={() => void save()}>
              {needsReload ? 'Save and reload' : 'Save'}
            </button>
          </div>
        </footer>
      </div>
    </dialog>
  );
}
