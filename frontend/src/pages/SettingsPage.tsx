import { useEffect, useState, type ReactNode } from 'react';
import {
  AppWindow, Cog, FolderOpen, Image as ImageIcon, Keyboard, MemoryStick, MessageCircle, Palette, type LucideIcon,
} from 'lucide-react';
import { AppearanceSettings } from '@/components/AppearanceSettings';
import { EngineChoices } from '@/components/EngineChoices';
import { ImageAppSettings } from '@/components/ImageAppSettings';
import { ModelFolders } from '@/components/ModelFolders';
import { PcCheck } from '@/components/PcCheck';
import { useApp } from '@/state/app';
import type { Settings } from '@/types';
import { api, errorText } from '@/utils/api';
import { ShorteningSettings } from '@/components/ShorteningSettings';

const CONTEXTS = [4096, 8192, 16384, 32768, 65536, 131072];

const SHORTCUTS: [string, string][] = [
  ['Enter', 'Send the message'],
  ['Shift + Enter', 'Start a new line'],
  ['Escape', 'Stop the reply'],
  ['Ctrl + Shift + O', 'New chat'],
  ['Ctrl + K', 'Search chats'],
  ['Ctrl + M', 'Change the model'],
  ['Ctrl + ,', 'Settings'],
];

function Section({ title, icon: Icon, children }: {
  title: string;
  icon: LucideIcon;
  children: ReactNode;
}) {
  return (
    <section aria-label={title}>
      <h2 className="mb-2 flex items-center gap-2 font-semibold">
        <Icon className="size-4 text-accent" aria-hidden="true" />
        {title}
      </h2>
      <div className="card space-y-6 p-5">{children}</div>
    </section>
  );
}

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
  const [token, setToken] = useState('');
  const [status, setStatus] = useState<{ text: string; bad: boolean } | null>(null);

  useEffect(() => {
    api
      .get<Settings>('/system/settings')
      .then(setSettings)
      .catch((error) => setStatus({ text: errorText(error), bad: true }));
  }, []);

  // The link in a chat goes straight to the settings for pictures.
  const loaded = settings !== null;
  useEffect(() => {
    if (loaded && window.location.hash) {
      document.getElementById(window.location.hash.slice(1))?.scrollIntoView();
    }
  }, [loaded]);

  const apply = async (changes: Partial<Settings>) => {
    setSettings(await api.patch<Settings>('/system/settings', changes));
    setStatus({ text: 'Saved', bad: false });
    if (['models_dir', 'model_folders', 'lm_studio'].some((name) => name in changes)) await refreshModels();
  };

  const save = async (changes: Partial<Settings>): Promise<boolean> => {
    try {
      await apply(changes);
      return true;
    } catch (error) {
      setStatus({ text: errorText(error), bad: true });
      return false;
    }
  };

  const saveToken = async () => {
    const value = token.trim();
    if (!value) return;
    if (await save({ hf_token: value })) setToken('');
  };

  const busy = engine?.status === 'installing' || engine?.status === 'loading';
  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto max-w-2xl space-y-7 px-5 pt-1 pb-16">
        {/* Stays in view, because it says whether a change further down was saved. */}
        <div className="sticky top-0 z-10 flex items-baseline justify-between gap-6 bg-bg py-2">
          <h1 className="text-xl font-semibold">Settings</h1>
          <span role="status" className={status?.bad ? 'text-sm text-bad' : 'text-sm text-muted'}>
            {status?.text}
          </span>
        </div>

        <Section title="Appearance" icon={Palette}>
          <AppearanceSettings />
        </Section>

        {settings && (
          <>
            <Section title="Chats" icon={MessageCircle}>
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
            </Section>
            <Section title="Memory" icon={MemoryStick}>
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
              <ShorteningSettings
                settings={settings}
                save={async (changes) => {
                  await save(changes);
                }}
              />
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
            </Section>
            <Section title="Models folders" icon={FolderOpen}>
              <Row
                title="Main folder"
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
              <ModelFolders settings={settings} apply={apply} />
              {settings.lm_studio_path && (
                <div className="space-y-1.5">
                  <label className="flex items-center justify-between gap-6 text-sm font-medium">
                    Use the models from LM Studio too
                    <input
                      type="checkbox"
                      className="switch"
                      checked={settings.lm_studio !== false}
                      onChange={(event) => void save({ lm_studio: event.target.checked })}
                    />
                  </label>
                  <p className="text-xs text-muted">
                    They run from where they are, <span className="break-all">{settings.lm_studio_path}</span>,
                    so you don't download them twice. The app never changes or deletes anything there.
                  </p>
                </div>
              )}
              <div className="space-y-1.5">
                <label htmlFor="hf-token" className="block text-sm font-medium">
                  Hugging Face token
                </label>
                <div className="flex flex-wrap gap-2">
                  <input
                    id="hf-token"
                    type="password"
                    autoComplete="off"
                    className="field min-w-0 flex-1"
                    placeholder={
                      settings.has_hf_token
                        ? 'Saved (paste a new token to replace it)'
                        : 'hf_...'
                    }
                    value={token}
                    onChange={(event) => setToken(event.target.value)}
                  />
                  <button
                    type="button"
                    className="btn-plain"
                    disabled={!token.trim()}
                    onClick={() => void saveToken()}
                  >
                    Save token
                  </button>
                  {settings.has_hf_token && !settings.hf_token_from_env && (
                    <button
                      type="button"
                      className="btn-plain"
                      onClick={() => void save({ hf_token: '' })}
                    >
                      Remove token
                    </button>
                  )}
                </div>
                <p className="text-xs text-muted">
                  {settings.has_hf_token
                    ? settings.hf_token_from_env
                      ? 'Using HF_TOKEN from your .env file. Enter a token here to override it.'
                      : 'A token is saved for gated models. Leave this empty to keep it.'
                    : 'Only needed for models that ask you to accept terms on huggingface.co first.'}
                </p>
              </div>
            </Section>
          </>
        )}

        {settings?.images && (
          <div id="pictures">
            <Section title="Pictures" icon={ImageIcon}>
              <ImageAppSettings images={settings.images} save={(images) => save({ images })} />
            </Section>
          </div>
        )}

        {settings && (
          <Section title="Other apps" icon={AppWindow}>
            <label className="flex items-center justify-between gap-6 text-sm font-medium">
              Let other apps use your models
              <input
                type="checkbox"
                className="switch"
                checked={settings.other_apps}
                onChange={(event) => void save({ other_apps: event.target.checked })}
              />
            </label>
            <p className="-mt-4 text-xs text-muted">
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
                  is one of yours. Any other name uses the model you have loaded. Your chats go first and
                  keep their models, so an app that needs another model waits until 2 minutes after your
                  last reply.
                </span>
              </p>
            )}
          </Section>
        )}

        <Section title="Engine" icon={Cog}>
          <p className="text-sm text-muted">
            {engine?.installed
              ? `llama.cpp ${engine.version}, using ${engine.backend}.`
              : 'llama.cpp gets set up the first time you load a model.'}
          </p>
          {engine?.problem && (
            <p className="text-sm text-warn">
              {engine.backend !== 'CUDA' && engine.wanted !== 'Vulkan' &&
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
          <EngineChoices busy={busy} />
          <PcCheck />
        </Section>

        <Section title="Keyboard" icon={Keyboard}>
          <dl className="grid grid-cols-[1fr_auto] items-center gap-y-2.5 text-sm">
            {SHORTCUTS.map(([keys, what]) => (
              <div key={keys} className="col-span-2 grid grid-cols-subgrid">
                <dt className="order-2">
                  <kbd className="rounded-md border bg-panel px-1.5 py-0.5 font-sans text-xs text-muted">{keys}</kbd>
                </dt>
                <dd>{what}</dd>
              </div>
            ))}
          </dl>
        </Section>
        <p className="text-center text-xs text-muted">
          Made with open source software.{' '}
          <a className="underline hover:text-text" href="/licenses.txt" target="_blank" rel="noreferrer">
            Licenses
          </a>
        </p>
      </div>
    </div>
  );
}
