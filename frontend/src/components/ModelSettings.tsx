import { useEffect, useRef, useState, type ReactNode } from 'react';
import { TriangleAlert } from 'lucide-react';
import { useApp } from '@/state/app';
import type { ModelChoices, ModelSettingsInfo } from '@/types';
import { api, errorText } from '@/utils/api';
import { describeContext, describeMemory, modelName } from '@/utils/format';
import { AdvancedSettings } from './AdvancedSettings';
import { FitBadge } from './FitBadge';
import { useDialog } from './useDialog';

const UNTOUCHED: ModelChoices = {
  context: null, gpu_layers: null, small_cache: null, pictures: null, expert_cache: null, temperature: null,
  thinking: null,
  max_tokens: null, top_p: null, top_k: null, min_p: null, repeat_penalty: null, seed: null,
  stop: null,
};
const ADVICE = [
  ['temperature', 'Creativity'], ['top_k', 'Top K'], ['top_p', 'Top P'], ['min_p', 'Min P'],
  ['repeat_penalty', 'Repeat penalty'],
] as const;
const CONTEXTS = [2048, 4096, 8192, 16384, 32768, 65536, 131072, 262144];

function Control({ title, value, hint, children }: {
  title: string;
  value: string;
  hint: string;
  children: ReactNode;
}) {
  return (
    <section className="space-y-1.5">
      <div className="flex items-baseline justify-between gap-3 text-sm">
        <h3 className="font-medium">{title}</h3>
        <span className="text-right text-muted">{value}</span>
      </div>
      {children}
      <p className="text-xs text-muted">{hint}</p>
    </section>
  );
}

function creativity(value: number): string {
  if (value <= 0.3) return 'focused';
  return value <= 0.9 ? 'balanced' : 'varied';
}

export function ModelSettings({ id, onClose }: { id: string; onClose: () => void }) {
  const { engine, loadModel, refreshModels } = useApp();
  const [saved, setSaved] = useState<ModelChoices | null>(null);
  const [info, setInfo] = useState<ModelSettingsInfo | null>(null);
  const [draft, setDraft] = useState<ModelChoices | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const previewed = useRef<string | null>(null);
  const dialog = useDialog();
  const query = new URLSearchParams({ model: id }).toString();

  useEffect(() => {
    const controller = new AbortController();
    api
      .get<ModelSettingsInfo>(`/models/settings?${query}`, controller.signal)
      .then((found) => {
        previewed.current = JSON.stringify([
          found.chosen.context, found.chosen.gpu_layers, found.chosen.small_cache, found.chosen.pictures,
        ]);
        setInfo(found);
        setSaved(found.chosen);
        setDraft(found.chosen);
      })
      .catch((caught) => !controller.signal.aborted && setError(errorText(caught)));
    return () => controller.abort();
  }, [query]);

  // Work out the memory again shortly after a choice changes.
  const context = draft?.context;
  const layers = draft?.gpu_layers;
  const smallCache = draft?.small_cache;
  const pictures = draft?.pictures;
  useEffect(() => {
    if (context === undefined || layers === undefined || smallCache === undefined) return;
    const nextKey = JSON.stringify([context, layers, smallCache, pictures]);
    if (previewed.current === nextKey) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      api
        .post<ModelSettingsInfo>(
          `/models/settings/preview?${query}`,
          { context, gpu_layers: layers, small_cache: smallCache, pictures },
          controller.signal,
        )
        .then((found) => {
          previewed.current = nextKey;
          setInfo(found);
          setError(null);
        })
        .catch((caught) => !controller.signal.aborted && setError(errorText(caught)));
    }, 120);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [context, layers, smallCache, pictures, query]);

  const loaded = engine?.status === 'ready' && engine.model === id;
  const needsReload =
    loaded &&
    (saved?.context !== draft?.context ||
      saved?.gpu_layers !== draft?.gpu_layers ||
      saved?.small_cache !== draft?.small_cache ||
      saved?.expert_cache !== draft?.expert_cache ||
      saved?.pictures !== draft?.pictures);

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
    const { estimate, defaults, max_context: most } = settings;
    const change = (changes: Partial<ModelChoices>) => setDraft({ ...choices, ...changes });
    const contexts = [...new Set([...CONTEXTS, ...(most ? [most] : []), ...(choices.context ? [choices.context] : [])])]
      .filter((value) => !most || value <= most || value === choices.context)
      .sort((a, b) => a - b);
    const automatic = settings.layers === null ? 0 : Math.round(estimate.gpu_share * settings.layers);
    const temperature = choices.temperature ?? defaults.temperature;
    const recommended = settings.recommended ?? {};
    const advised = recommended.temperature !== undefined;
    // A model can't look back further than it was trained for, whatever the usual setting is.
    const capped = most !== null && defaults.context === most;
    return (
      <>
        {Object.keys(recommended).length > 0 && (
          <section className="rounded-xl border bg-panel p-3 text-sm">
            <h3 className="font-medium">Recommended by the model's maker</h3>
            <p className="mt-1">
              {ADVICE.filter(([name]) => recommended[name] !== undefined)
                .map(([name, title]) => `${title} ${recommended[name]}`)
                .join(', ')}
            </p>
            <p className="mt-1 text-xs text-muted">
              These come with the model and stay as they are. What you change below is kept as your
              own setting for this model, and "Reset to recommended" brings these back. One chat can
              have its own creativity, in its instructions.
            </p>
          </section>
        )}

        <Control
          title="Conversation length"
          value={describeContext(choices.context ?? defaults.context)}
          hint="How much of a chat the model can look back on. A longer chat gets shortened with a summary. More takes more memory."
        >
          <select
            className="field"
            aria-label="Conversation length"
            value={choices.context ?? ''}
            onChange={(event) => change({ context: event.target.value ? Number(event.target.value) : null })}
          >
            <option value="">
              {capped ? 'The most it was trained for' : 'Your usual setting'} ({defaults.context.toLocaleString('en')} tokens)
            </option>
            {contexts
              .filter((value) => !(capped && value === most))
              .map((value) => (
                <option key={value} value={value}>
                  {value.toLocaleString('en')} tokens{value === most ? ', the most it was trained for' : ''}
                </option>
              ))}
          </select>
        </Control>

        {settings.layers !== null && (
          <Control
            title="Work on the graphics card"
            value={
              choices.gpu_layers === null && estimate.experts_in_ram
                ? 'Everything but some experts'
                : `${choices.gpu_layers ?? automatic} of ${settings.layers} layers`
            }
            hint="A model is a stack of layers. Each one on the graphics card makes replies faster. The app puts as many there as fit, so change this only to keep graphics memory free for something else."
          >
            <label className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                className="switch"
                checked={choices.gpu_layers === null}
                onChange={(event) => change({ gpu_layers: event.target.checked ? null : automatic })}
              />
              Let the app choose
            </label>
            {choices.gpu_layers !== null && (
              <input
                type="range"
                className="w-full accent-accent"
                aria-label="Layers on the graphics card"
                min={0}
                max={settings.layers}
                value={choices.gpu_layers}
                onChange={(event) => change({ gpu_layers: Number(event.target.value) })}
              />
            )}
          </Control>
        )}

        {settings.sees_pictures && (
          <Control
            title="Pictures"
            value={choices.pictures === false ? 'Off' : 'On'}
            hint="The part of the model that sees pictures takes memory, also when you don't use it. Without it, more of the model can fit on the graphics card."
          >
            <label className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                className="switch"
                checked={choices.pictures !== false}
                onChange={(event) => change({ pictures: event.target.checked ? null : false })}
              />
              Let this model see pictures
            </label>
          </Control>
        )}

        <Control
          title="Creativity"
          value={`${temperature}, ${creativity(temperature)}${choices.temperature !== null ? '' : advised ? " (recommended by the model's maker)" : ' (your usual setting)'}`}
          hint="Low gives focused, repeatable answers, good for facts and code. High gives more surprising ones, good for ideas and stories. It doesn't change memory."
        >
          <input
            type="range"
            className="w-full accent-accent"
            aria-label="Creativity"
            min={0}
            max={1.5}
            step={0.1}
            value={temperature}
            onChange={(event) => change({ temperature: Number(event.target.value) })}
          />
          {choices.temperature !== null && (
            <button
              type="button"
              className="text-xs text-accent hover:underline"
              onClick={() => change({ temperature: null })}
            >
              Use {advised ? 'the recommended' : 'your usual'} setting ({defaults.temperature})
            </button>
          )}
        </Control>

        <Control
          title="Thinking"
          value=""
          hint="Some models think before they answer. That helps with hard questions, and takes longer. Models that don't think ignore this."
        >
          <select
            className="field"
            aria-label="Thinking"
            value={choices.thinking ?? ''}
            onChange={(event) =>
              change({ thinking: (event.target.value || null) as ModelChoices['thinking'] })
            }
          >
            <option value="">Let the model decide</option>
            <option value="off">Off, for quick answers</option>
            <option value="brief">Brief, up to about a page</option>
            <option value="long">Longer, up to about 5 pages</option>
          </select>
        </Control>

        <AdvancedSettings choices={choices} defaults={defaults} recommended={recommended} hasExperts={settings.has_experts} change={change} />

        {settings.chat_format === false && (
          <p className="flex gap-2 text-sm text-warn">
            <TriangleAlert className="mt-0.5 size-4 shrink-0" />
            <span>
              This file doesn't say how to format a chat, so the app uses a common way. If replies
              look odd or never stop, download a newer version of this model.
            </span>
          </p>
        )}

        <section className="rounded-xl border bg-panel p-3 text-sm" aria-live="polite">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span>Needs about {describeMemory(estimate.gpu_memory, estimate.ram_memory)}</span>
            <FitBadge model={estimate} />
          </div>
          {settings.warning && (
            <p className="mt-2 flex gap-2 text-bad">
              <TriangleAlert className="mt-0.5 size-4 shrink-0" />
              <span>{settings.warning}</span>
            </p>
          )}
        </section>
      </>
    );
  };

  const untouched = draft && Object.values(draft).every((value) => value === null);
  return (
    <dialog
      ref={dialog}
      onCancel={onClose}
      onClick={(event) => event.target === event.currentTarget && onClose()}
      aria-labelledby="model-settings-title"
      className="m-auto max-h-[90dvh] w-full max-w-lg overflow-y-auto rounded-2xl border bg-raised text-text shadow-xl backdrop:bg-black/50"
    >
      <div className="space-y-5 p-5">
        <div>
          <h2 id="model-settings-title" className="font-semibold">
            Model settings
          </h2>
          <p className="text-sm break-all text-muted">{modelName(id)}</p>
          {info?.path && <p className="mt-1 text-xs break-all text-muted">{info.path}</p>}
        </div>
        {error && (
          <p role="alert" className="text-sm text-bad">
            {error}
          </p>
        )}
        {info && draft ? body(info, draft) : !error && <p className="text-sm text-muted">Loading</p>}
        <div className="flex flex-wrap items-center justify-end gap-2">
          <button
            className="btn mr-auto text-accent enabled:hover:bg-hover"
            disabled={!draft || untouched === true}
            onClick={() => setDraft(UNTOUCHED)}
          >
            Reset to recommended
          </button>
          <button className="btn-plain" onClick={onClose}>
            Cancel
          </button>
          <button className="btn-primary" disabled={!draft || saving} onClick={() => void save()}>
            {needsReload ? 'Save and reload' : 'Save'}
          </button>
        </div>
      </div>
    </dialog>
  );
}
