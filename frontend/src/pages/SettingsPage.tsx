import { useEffect, useState, type ReactNode } from 'react';
import { PcCheck } from '@/components/PcCheck';
import { useApp } from '@/state/app';
import type { Settings } from '@/types';
import { api, errorText } from '@/utils/api';
import { ShorteningSettings } from '@/components/ShorteningSettings';
import { applyTheme, readTheme, type Theme } from '@/utils/theme';

const CONTEXTS = [4096, 8192, 16384, 32768, 65536, 131072];

function Row({ title, hint, children }: { title: string; hint: string; children: ReactNode }) {
  return (
    <label className="block space-y-1.5">
      <span className="block text-sm font-medium">{title}</span>
      {children}
      <span className="block text-xs text-muted">{hint}</span>
    </label>
  );
}

export function SettingsPage() {
  const { engine, installEngine, refreshModels } = useApp();
  const [settings, setSettings] = useState<Settings | null>(null);
  const [status, setStatus] = useState<{ text: string; bad: boolean } | null>(null);
  const [theme, setTheme] = useState<Theme>(readTheme);

  useEffect(() => {
    api
      .get<Settings>('/system/settings')
      .then(setSettings)
      .catch((error) => setStatus({ text: errorText(error), bad: true }));
  }, []);

  const save = async (changes: Partial<Settings>) => {
    try {
      setSettings(await api.patch<Settings>('/system/settings', changes));
      setStatus({ text: 'Saved', bad: false });
      if ('models_dir' in changes) await refreshModels();
    } catch (error) {
      setStatus({ text: errorText(error), bad: true });
    }
  };

  const busy = engine?.status === 'installing' || engine?.status === 'loading';
  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto max-w-2xl space-y-8 px-5 pt-3 pb-16">
        <div className="flex items-baseline justify-between">
          <h1 className="text-xl font-semibold">Settings</h1>
          <span role="status" className={status?.bad ? 'text-sm text-bad' : 'text-sm text-muted'}>
            {status?.text}
          </span>
        </div>

        <Row title="Appearance" hint="System follows your Windows setting.">
          <select
            className="field"
            value={theme}
            onChange={(event) => {
              const next = event.target.value as Theme;
              setTheme(next);
              applyTheme(next);
            }}
          >
            <option value="system">System</option>
            <option value="light">Light</option>
            <option value="dark">Dark</option>
          </select>
        </Row>

        {settings && (
          <>
            <Row
              title="Instructions"
              hint="Every chat starts with these. For example, how you like answers written."
            >
              <textarea
                className="field min-h-28"
                defaultValue={settings.system_prompt}
                onBlur={(event) =>
                  event.target.value !== settings.system_prompt &&
                  void save({ system_prompt: event.target.value })
                }
              />
            </Row>
            <Row
              title={`Creativity: ${settings.temperature}`}
              hint="Lower is more focused and predictable. Higher is more varied. Each model can have its own, under My models."
            >
              <input
                type="range"
                className="w-full accent-accent"
                min={0}
                max={1.5}
                step={0.1}
                value={settings.temperature}
                onChange={(event) =>
                  setSettings({ ...settings, temperature: Number(event.target.value) })
                }
                onPointerUp={() => void save({ temperature: settings.temperature })}
                onKeyUp={() => void save({ temperature: settings.temperature })}
              />
            </Row>
            <Row
              title="Conversation length"
              hint="How much of a chat a model can look back on. More needs more memory. Applies the next time a model loads. Each model can have its own, under My models."
            >
              <select
                className="field"
                value={settings.context}
                onChange={(event) => void save({ context: Number(event.target.value) })}
              >
                {[...new Set([...CONTEXTS, settings.context])]
                  .sort((a, b) => a - b)
                  .map((value) => (
                    <option key={value} value={value}>
                      {value.toLocaleString('en')} tokens
                    </option>
                  ))}
              </select>
            </Row>
            <ShorteningSettings settings={settings} save={save} />
            <Row
              title="Free the memory of a model that isn't used"
              hint="The model loads again when you send a message, which takes a moment."
            >
              <select
                className="field"
                value={settings.unload_after ?? ''}
                onChange={(event) =>
                  void save({ unload_after: event.target.value ? Number(event.target.value) : null })
                }
              >
                {[5, 15, 30, 60, 120].map((minutes) => (
                  <option key={minutes} value={minutes}>
                    After {minutes < 60 ? `${minutes} minutes` : minutes === 60 ? '1 hour' : '2 hours'}
                  </option>
                ))}
                <option value="">Never, keep it loaded</option>
              </select>
            </Row>
            <Row
              title="Models folder"
              hint="Pick a drive with plenty of space. An LM Studio models folder works too. Leave it empty for the default."
            >
              <input
                key={settings.models_dir ?? ''}
                className="field"
                defaultValue={settings.models_dir ?? ''}
                placeholder={settings.models_path}
                onBlur={(event) =>
                  event.target.value !== (settings.models_dir ?? '') &&
                  void save({ models_dir: event.target.value || null })
                }
              />
            </Row>
          </>
        )}

        {settings && (
          <section className="space-y-2">
            <label className="flex items-center gap-2.5 text-sm font-medium">
              <input
                type="checkbox"
                className="size-4 accent-accent"
                checked={settings.other_apps}
                onChange={(event) => void save({ other_apps: event.target.checked })}
              />
              Let other apps use your models
            </label>
            <p className="text-xs text-muted">
              For programs on this PC that work with OpenAI's API, such as code editors. Other PCs
              and websites can't use it. Congenial Doodle has to be open.
            </p>
            {settings.other_apps && (
              <p className="text-sm">
                Address for the other app:{' '}
                <code className="rounded bg-hover px-1.5 py-0.5 select-all">
                  {window.location.origin}/v1
                </code>
                <span className="mt-1 block text-xs text-muted">
                  If it asks for a key, any text works. A model that the app names gets loaded if it
                  is one of yours. Any other name uses the model you have loaded.
                </span>
              </p>
            )}
          </section>
        )}

        <section className="space-y-2">
          <h2 className="text-sm font-medium">Engine</h2>
          <p className="text-sm text-muted">
            {engine?.installed
              ? `llama.cpp ${engine.version}, using ${engine.backend}.`
              : 'llama.cpp gets set up the first time you load a model.'}
          </p>
          {engine?.problem && (
            <p className="text-sm text-warn">
              {engine.backend !== 'CUDA' &&
                `The usual engine for your graphics card didn't work, so the app uses ${engine.backend}. `}
              {engine.problem} Choose Update engine to try again.
            </p>
          )}
          <button className="btn-plain" disabled={busy} onClick={() => installEngine().catch(() => undefined)}>
            {engine?.status === 'installing'
              ? 'Setting up'
              : engine?.installed
                ? 'Update engine'
                : 'Set up now'}
          </button>
        </section>
        <PcCheck />
      </div>
    </div>
  );
}
