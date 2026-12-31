import { useEffect, useState } from 'react';
import type { ImageAppState, ImageChoices, ImageKind, ImageSettings, Wording } from '@/types';
import { api } from '@/utils/api';

const KINDS: Record<ImageKind, { name: string; models: string }> = {
  sentences: { name: 'Sentences', models: 'FLUX, Z-Image, Qwen-Image, SD 3.5' },
  sdxl: { name: 'A sentence and key words', models: 'SDXL and most models made from it' },
  phrases: { name: 'Short phrases', models: 'Stable Diffusion 1.5 and 2, SD Turbo' },
  tags: { name: 'Anime tags', models: 'Illustrious, NoobAI, Animagine' },
  pony: { name: 'Pony', models: 'Pony Diffusion V6 and models made from it' },
  anima: { name: 'Anima', models: 'Anima' },
};

interface Props {
  reads: NonNullable<ImageAppState['reads']>;
  images: ImageSettings;
  busy: boolean;
  change: (changes: Partial<ImageSettings>) => Promise<void>;
}

/** Which words the image model gets, and the instruction that the chat model writes them with. */
export function ImageWording({ reads, images, busy, change }: Props) {
  const [choices, setChoices] = useState<ImageChoices | null>(null);
  useEffect(() => {
    api.get<ImageChoices>('/images/choices').then(setChoices).catch(() => undefined);
  }, [images]);

  const { model, kind } = reads;
  const chosen = images.kinds[model];
  const choose = (value: string) => {
    const kinds = { ...images.kinds };
    if (value) kinds[model] = value as ImageKind;
    else delete kinds[model];
    return change({ kinds });
  };
  const own = images.wordings[kind];
  const write = (changes: Partial<Wording> | null) => {
    const wordings = { ...images.wordings };
    if (changes) wordings[kind] = { ...own, ...changes };
    else delete wordings[kind];
    return change({ wordings });
  };

  const now = choices?.kinds[kind];
  const text = (name: keyof Wording, title: string, hint: string, rows: number) =>
    now && (
      <label className="block space-y-1.5">
        <span className="block text-sm font-medium">{title}</span>
        <textarea
          key={`${kind} ${now[name]}`}
          className="field resize-y"
          rows={rows}
          defaultValue={now[name]}
          maxLength={name === 'instruction' ? 6000 : 2000}
          onBlur={({ target }) => target.value !== now[name] && void write({ [name]: target.value })}
        />
        <span className="block text-xs text-muted">{hint}</span>
      </label>
    );

  return (
    <div className="space-y-3">
      <label className="block space-y-1.5">
        <span className="block text-sm font-medium">What the image model understands</span>
        <select
          className="field"
          value={chosen ?? ''}
          disabled={busy || !model}
          onChange={(event) => void choose(event.target.value)}
        >
          <option value="">{chosen ? 'Automatic' : `Automatic (${KINDS[kind].name.toLowerCase()})`}</option>
          {Object.entries(KINDS).map(([id, { name, models }]) => (
            <option key={id} value={id}>
              {name}: {models}
            </option>
          ))}
        </select>
        <span className={`block text-xs ${reads.sure ? 'text-muted' : 'text-warn'}`}>
          {reads.sure
            ? 'Your request is turned into this form, because image models learned from different kinds of text.'
            : `The app can't tell for ${model || 'this model'}. The page you got it from often says which prompts it wants. If that is tags, choose it here.`}
        </span>
      </label>
      <details className="rounded-lg border px-3 py-2">
        <summary className="cursor-pointer text-sm">
          Instruction and fixed words for &ldquo;{KINDS[kind].name}&rdquo;{own && ', changed by you'}
        </summary>
        <div className="space-y-4 py-3">
          {text('instruction', 'Instruction for the chat model', 'What the chat model is told when it turns your request into a description.', 9)}
          {text('before', 'Always in front', 'Fixed words that the makers of these models recommend.', 2)}
          {text('avoid', 'What to avoid', 'Fast models at guidance 1 ignore this. Your own ComfyUI workflow keeps what is in it instead.', 2)}
          {own && (
            <button type="button" className="btn-plain" disabled={busy} onClick={() => void write(null)}>
              Back to the original
            </button>
          )}
        </div>
      </details>
    </div>
  );
}
