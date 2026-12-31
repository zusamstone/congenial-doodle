import { useEffect, useState, type ReactNode } from 'react';
import { useApp } from '@/state/app';
import type { OutsideEngineName, Settings } from '@/types';
import { api, errorText } from '@/utils/api';
import { Info } from './Info';

type Choice = OutsideEngineName | 'own';

interface Check {
  found: boolean;
  models: string[];
  problem: string | null;
}

/** What a setting is called where the person sets it. */
const SETTINGS: Record<string, string> = {
  context: 'conversation length',
  temperature: 'creativity',
  thinking: 'thinking',
  max_tokens: 'longest reply',
  top_p: 'Top P',
  top_k: 'Top K',
  min_p: 'Min P',
  repeat_penalty: 'repeat penalty',
  seed: 'seed',
  stop: 'stop texts',
};

/** Each engine in plain words: what it is, which cards it suits, and what it takes to get. */
const ENGINES: { id: Choice; name: string; short: string; card?: RegExp; about: ReactNode }[] = [
  {
    id: 'own',
    name: 'Built in',
    short: 'llama.cpp, which comes with the app',
    about: (
      <>
        <p>
          The engine that comes with Congenial Doodle. It runs any model in the common GGUF
          format, on NVIDIA, AMD and Intel graphics cards or on the processor alone.
        </p>
        <p>
          Good: nothing to install, the widest choice of models, and all of the app's help
          with memory. Less good: newer engines are faster with some models on some cards.
        </p>
      </>
    ),
  },
  {
    id: 'ollama',
    name: 'Ollama',
    short: 'a popular program that keeps and runs models in the background',
    about: (
      <>
        <p>
          A free program that downloads models and runs them in the background. It works with
          NVIDIA and AMD cards, and without a card. It is built on llama.cpp too, so expect
          about the same speed as the built-in engine.
        </p>
        <p>
          Good: if your models are already in Ollama, you don't download them twice, and it
          obeys every setting of the app. Less good: it isn't faster.
        </p>
        <p>To get it: install Ollama from ollama.com and add a model there. It then runs by itself.</p>
      </>
    ),
  },
  {
    id: 'lm_studio',
    name: 'LM Studio',
    short: 'the chat app, used as an engine',
    about: (
      <>
        <p>
          LM Studio's own engine, for NVIDIA, AMD and Intel cards. It is also built on
          llama.cpp, so the speed is about the same.
        </p>
        <p>
          Good: models stay loaded the way you set them up in LM Studio. Less good: the app
          can't unload them or see their memory. Your LM Studio model files already work in
          the built-in engine without this, under Models folders, and that keeps all of the
          app's help.
        </p>
        <p>To get it: in LM Studio, open the Developer page, start the server and load a model.</p>
      </>
    ),
  },
  {
    id: 'strata',
    name: 'Strata',
    short: 'a newer engine for big models on small cards',
    about: (
      <>
        <p>
          An engine made for big models built from many small experts, such as Qwen4 35B. It
          keeps the experts on the card, in memory or on the SSD as needed. It supports NVIDIA
          RTX 20 to 50, newer AMD Radeon and Intel Arc cards.
        </p>
        <p>
          Good: often clearly faster than llama.cpp with those models. Less good: it runs only
          the models it has its own packs for, not your GGUF files, it is young, and Windows
          warns about its installer because it isn't signed.
        </p>
        <p>
          To get it: install it from github.com/Niko1221/Strata, start a model with
          "strata launch" and choose access for this computer only.
        </p>
      </>
    ),
  },
  {
    id: 'basalt',
    name: 'Basalt',
    short: 'the fastest engine, only for RTX 50 cards',
    card: /RTX\s*50\d\d/i,
    about: (
      <>
        <p>
          An engine written only for NVIDIA RTX 50 cards. In outside tests on an RTX 5090 it
          was about two to three times as fast as llama.cpp.
        </p>
        <p>
          Good: speed. Less good: it runs about a dozen model families from its own .basalt
          packs, not your GGUF files. It needs Python tools and NVIDIA's CUDA 13 files, and a
          new version comes every few days and sometimes breaks the last one.
        </p>
        <p>
          To get it: follow the installation guide at github.com/jesdga95/basalt, download a
          pack and start it with "basalt serve".
        </p>
      </>
    ),
  },
  {
    id: 'basalt_ada',
    name: 'Basalt-Ada',
    short: 'Basalt, rebuilt by one person for RTX 40 cards',
    card: /RTX\s*40\d\d/i,
    about: (
      <>
        <p>
          A copy of Basalt changed to run on NVIDIA RTX 40 cards, by one developer
          (KurrynDev13 on GitHub). It isn't made by Basalt's author.
        </p>
        <p>
          Good: it brings Basalt's way of working to RTX 40 cards and uses Basalt's packs.
          Less good: it is new, few people have tested it, and nobody but its maker has
          checked it. It needs the same tools as Basalt. Try it only if you are comfortable
          with fixing an installation yourself.
        </p>
        <p>To get it: github.com/KurrynDev13/Basalt-Ada, then as for Basalt.</p>
      </>
    ),
  },
  {
    id: 'other',
    name: 'Another engine',
    short: 'anything on this PC that speaks the common format',
    about: (
      <p>
        Any other engine on this PC that takes chats in OpenAI's format, such as llama.cpp's own
        server, KoboldCpp or Jan. Enter the address it shows when it starts. The app sends it
        only the settings that every engine understands.
      </p>
    ),
  },
];

const list = (names: string[]) => names.map((name) => SETTINGS[name] ?? name).join(', ');

/** Which engine runs models: the app's own, or also one that the person runs themselves. */
export function EngineSettings({ settings, save }: {
  settings: Settings;
  save: (changes: Partial<Settings>) => Promise<boolean>;
}) {
  const { hardware } = useApp();
  const chosen: Choice = settings.outside_engine ?? 'own';
  const known = settings.outside_engine ? settings.outside_engines?.[settings.outside_engine] : undefined;
  // With what it was about, so that the answer for one engine is never shown for the next.
  const [checked, setChecked] = useState<(Check & { of: string }) | null>(null);
  const [key, setKey] = useState('');
  const address = settings.outside_address ?? '';
  const cards = hardware?.gpus.map((gpu) => gpu.name) ?? [];
  const asked = `${chosen} ${address} ${settings.has_outside_key}`;

  useEffect(() => {
    if (chosen === 'own') return;
    let current = true;
    api
      .post<Check>('/system/outside-engine/check', { engine: chosen, address })
      .catch((error): Check => ({ found: false, models: [], problem: errorText(error) }))
      .then((result) => current && setChecked({ ...result, of: asked }));
    return () => {
      current = false;
    };
  }, [chosen, address, asked]);
  const check = checked?.of === asked ? checked : null;

  if (!settings.outside_engines) return null;
  const name = chosen === 'other' ? 'the other engine' : known?.name;
  return (
    <fieldset className="space-y-3">
      <legend className="text-sm font-medium">Engine for your chats</legend>
      <p className="text-xs text-muted">
        An engine is the program that runs a model. The built-in one is always there. If you
        run another one on this PC, its models appear in your model list too.
      </p>
      <div className="space-y-2">
        {ENGINES.map((engine) => {
          const suits = engine.card && cards.length > 0 ? cards.some((card) => engine.card?.test(card)) : null;
          return (
            <div key={engine.id} className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
              <label className="flex min-w-0 items-center gap-2">
                <input
                  type="radio"
                  name="engine"
                  className="size-4 accent-accent"
                  checked={chosen === engine.id}
                  onChange={() =>
                    void save({
                      outside_engine: engine.id === 'own' ? null : engine.id,
                      outside_address: '',
                    })
                  }
                />
                <span className="font-medium">{engine.name}</span>
                <span className="text-muted">{engine.short}</span>
              </label>
              {suits === true && <span className="rounded-md bg-good/12 px-1.5 py-0.5 text-xs text-good">Works with your card</span>}
              {suits === false && <span className="rounded-md bg-hover px-1.5 py-0.5 text-xs text-muted">Not for your card</span>}
              <Info label={engine.name}>{engine.about}</Info>
            </div>
          );
        })}
      </div>

      {chosen !== 'own' && known && (
        <div className="space-y-3 rounded-xl border bg-panel p-3">
          <label className="block space-y-1">
            <span className="block text-sm font-medium">Address on this PC</span>
            <input
              key={`${chosen} ${address}`}
              className="field"
              defaultValue={address}
              placeholder={known.address}
              onBlur={(event) =>
                event.target.value.trim() !== address &&
                void save({ outside_address: event.target.value.trim() })
              }
            />
            <span className="block text-xs text-muted">
              Leave it empty unless you changed the port. Only an address on this PC is accepted,
              so chats never go to another computer.
            </span>
          </label>
          <label className="block space-y-1">
            <span className="block text-sm font-medium">Key</span>
            <input
              type="password"
              autoComplete="off"
              className="field"
              value={key}
              placeholder={settings.has_outside_key ? 'Saved (enter a new one to replace it)' : 'Only if the engine asks for one'}
              onChange={(event) => setKey(event.target.value)}
              onBlur={() => {
                if (key.trim()) void save({ outside_key: key.trim() }).then((saved) => saved && setKey(''));
              }}
            />
          </label>
          <p role="status" className={check && !check.found ? 'text-sm text-warn' : 'text-sm'}>
            {check === null
              ? 'Looking for it'
              : check.found
                ? check.models.length === 0
                  ? `Found ${name}, but it has no model yet. Add one there first.`
                  : `Found ${name}, with ${check.models.length === 1 ? '1 model' : `${check.models.length} models`}. Choose one in the model list.`
                : check.problem}
          </p>
          <div className="space-y-1 text-xs text-muted">
            <p className="font-medium text-text">What changes with a model of {name}</p>
            <ul className="list-disc space-y-1 pl-4">
              <li>
                It loads its models itself. So the app can't say whether one fits this PC, and
                doesn't split it between the graphics card and memory.
              </li>
              <li>
                {known.ignores.length === 0
                  ? 'It obeys every setting of a model and of a chat.'
                  : `It obeys these settings: ${list(known.takes)}. It ignores these: ${list(known.ignores)}.`}
                {known.ignores.includes('context') &&
                  ' Set the conversation length in the engine itself. The app reads it from there when the engine tells it, and otherwise shortens long chats by your usual length.'}
              </li>
              <li>
                {known.frees
                  ? 'The app can ask it to unload a model. So freeing memory after a while, and making room for pictures, still work.'
                  : "The app can't make it unload a model. Something else that needs the graphics card, such as making pictures, may not find room while its model is loaded."}
              </li>
              <li>
                {known.measures
                  ? 'The memory a model takes is shown after its first reply.'
                  : "The memory a model takes isn't shown."}
              </li>
              <li>
                Pictures in a chat work when the engine says that the model sees them. Other
                apps that use the local server get only the app's own models.
              </li>
              <li>Your own models still run in the built-in engine.</li>
            </ul>
          </div>
        </div>
      )}
    </fieldset>
  );
}
