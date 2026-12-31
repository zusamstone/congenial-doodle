import type { ReactNode } from 'react';
import type { ImageAppState, ImageNumbers as Numbers, ImageSettings } from '@/types';

const SIZES = [
  [512, 512], [768, 768], [1024, 1024], [832, 1216], [1216, 832], [768, 1344], [1344, 768],
];
const shape = (width: number, height: number) =>
  width === height ? 'square' : width > height ? 'wide' : 'tall';
const sizeOf = ({ width, height }: Pick<Numbers, 'width' | 'height'>) => `${width} × ${height}`;

interface Props {
  app: ImageAppState;
  images: ImageSettings;
  busy: boolean;
  change: (changes: Partial<ImageSettings>) => Promise<void>;
}

/** Size, steps, guidance, sampler and scheduler of one image model, next to what suits it. */
export function ImageNumbers({ app, images, busy, change }: Props) {
  const { reads, recommended, recipe } = app;
  if (!reads || !recommended || !recipe) return null;
  const { model } = reads;
  const own = images.numbers[model] ?? {};
  const choose = (changes: { [name in keyof Numbers]?: Numbers[name] | null } | null) => {
    const numbers = { ...images.numbers };
    const chosen = Object.entries({ ...own, ...changes }).filter(([, value]) => value != null);
    if (changes && chosen.length) numbers[model] = Object.fromEntries(chosen);
    else delete numbers[model];
    return change({ numbers });
  };

  const field = (title: string, differs: boolean, advised: string, hint: string, control: ReactNode) => (
    <label className="block space-y-1.5">
      <span className="flex items-baseline justify-between gap-2 text-sm font-medium">
        {title}
        <span className={`text-xs font-normal ${differs ? 'text-warn' : 'text-good'}`}>
          {differs ? `Recommended: ${advised}` : 'Recommended'}
        </span>
      </span>
      {control}
      <span className="block text-xs text-muted">{hint}</span>
    </label>
  );
  const number = (name: 'steps' | 'guidance', title: string, hint: string) =>
    field(title, recipe[name] !== recommended[name], String(recommended[name]), hint,
      <input
        key={`${name} ${recipe[name]}`}
        type="number"
        min={name === 'steps' ? 1 : 0}
        max={name === 'steps' ? 150 : 30}
        step={name === 'steps' ? 1 : 0.5}
        className="field"
        defaultValue={recipe[name]}
        onBlur={({ target }) => {
          const value = target.value === '' ? null : Number(target.value);
          if (value !== recipe[name]) void choose({ [name]: value === recommended[name] ? null : value });
        }}
      />,
    );
  const way = (name: 'sampler' | 'scheduler', title: string, hint: string, names: string[]) =>
    names.length > 0 &&
    field(title, recipe[name] !== recommended[name], recommended[name] || 'the app\'s own', hint,
      <select
        className="field"
        value={recipe[name]}
        disabled={busy}
        onChange={({ target }) =>
          void choose({ [name]: target.value === recommended[name] ? null : target.value })
        }
      >
        {[...new Set([recommended[name], ...names])].map((one) => (
          <option key={one} value={one}>
            {one || 'Automatic'}
          </option>
        ))}
      </select>,
    );

  const sizes = new Map(
    [[recommended.width, recommended.height], ...SIZES, [recipe.width, recipe.height]].map(
      ([width, height]) => [sizeOf({ width, height }), { width, height }],
    ),
  );
  return (
    <div className="space-y-3">
      <p className="text-xs text-muted">
        {app.family && app.source ? (
          <>
            {reads.sure ? `Recommended for ${app.family}` : `The app takes this for ${app.family} and recommends that`}, from{' '}
            <a className="underline" href={app.source} target="_blank" rel="noreferrer">
              {app.by_maker ? 'its maker' : 'ComfyUI\'s example'}
            </a>
            . What isn't said there is the usual value.
          </>
        ) : (
          "The app has no recommendation for this model, so these are usual values. The page you got it from often says what suits it."
        )}
      </p>
      <div className="grid gap-4 sm:grid-cols-2">
        {field(
          'Size', sizeOf(recipe) !== sizeOf(recommended), sizeOf(recommended),
          'Image models are made for one size. Others can give doubled or cut off things.',
          <select
            className="field"
            value={sizeOf(recipe)}
            disabled={busy}
            onChange={({ target }) =>
              void choose(
                target.value === sizeOf(recommended)
                  ? { width: null, height: null }
                  : sizes.get(target.value)!,
              )
            }
          >
            {[...sizes].map(([name, { width, height }]) => (
              <option key={name} value={name}>
                {name}, {shape(width, height)}
              </option>
            ))}
          </select>,
        )}
        {number('steps', 'Steps', 'How often it goes over the picture. More take longer.')}
        {number('guidance', 'Guidance', 'How closely it follows the description. At 1, it ignores what to avoid.')}
        {way('sampler', 'Sampler', 'How each step is worked out.', app.samplers)}
        {way('scheduler', 'Scheduler', 'How the work is divided over the steps.', app.schedulers)}
      </div>
      {Object.keys(own).length > 0 && (
        <button type="button" className="btn-plain" disabled={busy} onClick={() => void choose(null)}>
          Use what is recommended
        </button>
      )}
    </div>
  );
}
