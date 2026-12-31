import { useCallback, useEffect, useState } from 'react';
import { LoaderCircle } from 'lucide-react';
import type { ImageAppState, ImageSettings } from '@/types';
import { api, errorText } from '@/utils/api';
import { BuiltInImages } from './BuiltInImages';
import { ImageStyles } from './ImageStyles';
import { ImageWording } from './ImageWording';

const SIZES = [
  [512, 512], [768, 768], [1024, 1024], [832, 1216], [1216, 832], [768, 1344], [1344, 768],
];
const shape = (width: number, height: number) =>
  width === height ? 'square' : width > height ? 'wide' : 'tall';

interface Props {
  images: ImageSettings;
  save: (images: ImageSettings) => Promise<boolean>;
}

/** Chooses the built-in generator or an image app to make the pictures, and chooses how it makes them. */
export function ImageAppSettings({ images, save }: Props) {
  const [app, setApp] = useState<ImageAppState | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<{ text: string; bad: boolean } | null>(null);

  const look = useCallback(async () => setApp(await api.get<ImageAppState>('/images/')), []);
  useEffect(() => {
    api.get<ImageAppState>('/images/').then(setApp).catch(() => undefined);
  }, []);

  const during = async (work: () => Promise<void>) => {
    setBusy(true);
    setNote(null);
    try {
      await work();
    } catch (error) {
      setNote({ text: errorText(error), bad: true });
    } finally {
      setBusy(false);
    }
  };
  const change = (changes: Partial<ImageSettings>) =>
    during(async () => {
      if (await save({ ...images, ...changes })) await look();
    });
  const connect = (url: string) => change({ url, model: '', source: 'app' });
  const builtIn = images.source === 'built_in' || (!images.source && !images.url);
  // Numbers that were chosen for the models of one are wrong for those of the other.
  const choose = (source: 'built_in' | 'app') =>
    change({ source, width: null, height: null, steps: null, guidance: null });

  const find = () =>
    during(async () => {
      const found = await api.get<{ url: string; name: string }[]>('/images/find');
      if (!found.length) {
        setNote({ text: 'No open image app found. Start it, or enter its address below.', bad: true });
      } else if (await save({ ...images, url: found[0].url, model: '', source: 'app' })) await look();
    });
  const takeWorkflow = () =>
    during(async () => {
      await api.post('/images/workflow');
      await look();
      setNote({ text: 'Pictures are now made with the workflow of your newest one.', bad: false });
    });
  const forgetWorkflow = () =>
    during(async () => {
      await api.delete('/images/workflow');
      await look();
    });

  const number = (name: 'steps' | 'guidance', title: string, hint: string, automatic?: number) => (
    <label className="block space-y-1.5">
      <span className="block text-sm font-medium">{title}</span>
      <input
        key={`${name} ${images[name]}`}
        type="number"
        min={name === 'steps' ? 1 : 0}
        max={name === 'steps' ? 150 : 30}
        step={name === 'steps' ? 1 : 0.5}
        className="field"
        defaultValue={images[name] ?? ''}
        placeholder={automatic === undefined ? 'Automatic' : `Automatic (${automatic})`}
        onBlur={(event) => {
          const value = event.target.value === '' ? null : Number(event.target.value);
          if (value !== images[name]) void change({ [name]: value });
        }}
      />
      <span className="block text-xs text-muted">{hint}</span>
    </label>
  );

  const usesWorkflow = Boolean(app?.takes_workflows && app.has_workflow);
  const size = images.width && images.height ? `${images.width}x${images.height}` : '';
  const sizes = SIZES.map(([width, height]) => `${width}x${height}`);
  return (
    <>
      <fieldset className="space-y-2">
        <legend className="mb-1.5 text-sm font-medium">What makes the pictures in chats</legend>
        {([
          ['built_in', 'Congenial Doodle', 'Nothing else to install. You only download an image model.'],
          ['app', 'An image app that you run', 'ComfyUI, or a Stable Diffusion web UI such as Forge, SD.Next or AUTOMATIC1111, on this PC.'],
        ] as const).map(([source, name, hint]) => (
          <label key={source} className="flex gap-3 text-sm">
            <input
              type="radio"
              name="image-source"
              className="mt-1 accent-accent"
              checked={builtIn === (source === 'built_in')}
              disabled={busy}
              onChange={() => void choose(source)}
            />
            <span>
              {name}
              <span className="block text-xs text-muted">{hint}</span>
            </span>
          </label>
        ))}
      </fieldset>

      {builtIn && <BuiltInImages busy={busy} change={change} onModels={look} />}
      {builtIn && note && <p role="alert" className="text-xs text-bad">{note.text}</p>}

      {!builtIn && <div className="space-y-1.5">
        <label htmlFor="image-app" className="block text-sm font-medium">
          Address of the image app
        </label>
        <div className="flex flex-wrap gap-2">
          <input
            id="image-app"
            key={images.url ?? ''}
            className="field min-w-0 flex-1"
            defaultValue={images.url ?? ''}
            placeholder="http://127.0.0.1:8188"
            onBlur={(event) =>
              event.target.value !== (images.url ?? '') && void connect(event.target.value)
            }
          />
          <button type="button" className="btn-plain" disabled={busy} onClick={() => void find()}>
            {busy && <LoaderCircle className="size-4 animate-spin" />} Find it for me
          </button>
        </div>
        <p role="status" className="text-xs">
          {app?.connected ? (
            <span className="text-good">Connected to {app.name}.</span>
          ) : (
            <span className={app?.problem ? 'text-bad' : 'text-muted'}>
              {app?.problem ?? 'Only apps on this PC can be used, so what you ask for stays here.'}
            </span>
          )}
        </p>
        {note && (
          <p role="alert" className={note.bad ? 'text-xs text-bad' : 'text-xs text-good'}>
            {note.text}
          </p>
        )}
        <p className="text-xs text-muted">
          Web UIs have to be started with <code>--api</code>.
        </p>
      </div>}

      {app?.connected && app.takes_workflows && (
        <div className="space-y-1.5">
          <p className="text-sm font-medium">Workflow</p>
          <div className="flex flex-wrap gap-2">
            <button type="button" className="btn-plain" disabled={busy} onClick={() => void takeWorkflow()}>
              Use the one of my newest picture
            </button>
            {app.has_workflow && (
              <button type="button" className="btn-plain" disabled={busy} onClick={() => void forgetWorkflow()}>
                Back to the simple one
              </button>
            )}
          </div>
          <p className="text-xs text-muted">
            {app.has_workflow
              ? 'Pictures use your own ComfyUI workflow, with its model, size and steps. Only the description and the seed change.'
              : 'The simple one works for models that are one file, such as SDXL. For others, such as FLUX.2 or Z-Image, make a picture in ComfyUI first and take over its workflow here.'}
          </p>
        </div>
      )}

      {app?.connected && !usesWorkflow && (
        <>
          {!builtIn && <label className="block space-y-1.5">
            <span className="block text-sm font-medium">Image model</span>
            <select
              className="field"
              value={images.model}
              disabled={busy}
              onChange={(event) => void change({ model: event.target.value })}
            >
              <option value="">
                {app.takes_workflows ? 'The first one' : 'The one that is chosen in the image app'}
              </option>
              {[...new Set([...app.models, ...(images.model ? [images.model] : [])])].map((name) => (
                <option key={name} value={name}>
                  {name}
                </option>
              ))}
            </select>
          </label>}
          <label className="block space-y-1.5">
            <span className="block text-sm font-medium">Size</span>
            <select
              className="field"
              value={size}
              disabled={busy}
              onChange={(event) => {
                const [width, height] = event.target.value.split('x').map(Number);
                void change(height ? { width, height } : { width: null, height: null });
              }}
            >
              <option value="">
                Automatic{app.recipe && !size ? ` (${app.recipe.width} × ${app.recipe.height})` : ''}
              </option>
              {[...new Set([...sizes, ...(size ? [size] : [])])].map((value) => {
                const [width, height] = value.split('x').map(Number);
                return (
                  <option key={value} value={value}>
                    {width} × {height}, {shape(width, height)}
                  </option>
                );
              })}
            </select>
          </label>
          <div className="grid gap-4 sm:grid-cols-2">
            {number('steps', 'Steps', 'More take longer. Fast models, such as Turbo ones, need 4 to 9.', app.recipe?.steps)}
            {number('guidance', 'Guidance', 'How closely it follows the description. Fast models need 1.', app.recipe?.guidance)}
          </div>
        </>
      )}

      {app?.connected && app.reads && (
        <ImageWording key={app.reads.model} reads={app.reads} images={images} busy={busy} change={change} />
      )}
      <ImageStyles images={images} change={change} />

      <div className="space-y-1.5">
        <label className="flex items-center justify-between gap-6 text-sm font-medium">
          Let the chat model write the description
          <input
            type="checkbox"
            className="switch"
            checked={images.describe}
            onChange={(event) => void change({ describe: event.target.checked })}
          />
        </label>
        <p className="text-xs text-muted">
          It turns what you ask for into words that suit the image model. "Now at night" works too,
          because it knows what came before. Turn it off to have your own words used.
        </p>
      </div>
      <div className="space-y-1.5">
        <label className="flex items-center justify-between gap-6 text-sm font-medium">
          Make room on the graphics card
          <input
            type="checkbox"
            className="switch"
            checked={images.make_room}
            onChange={(event) => void change({ make_room: event.target.checked })}
          />
        </label>
        <p className="text-xs text-muted">
          If both models don't fit, the chat model leaves while a picture is made and comes back by
          itself.{!builtIn && ' Turn it off if your image app uses another graphics card.'}
        </p>
      </div>
    </>
  );
}
