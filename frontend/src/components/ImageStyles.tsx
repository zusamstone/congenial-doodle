import { useEffect, useState } from 'react';
import { Pencil, Plus, Trash2 } from 'lucide-react';
import type { ImageChoices, ImageSettings, ImageStyle } from '@/types';
import { api } from '@/utils/api';

interface Props {
  images: ImageSettings;
  change: (changes: Partial<ImageSettings>) => Promise<void>;
}

/** The styles that can be chosen for a picture: a few to start with, and the person's own. */
export function ImageStyles({ images, change }: Props) {
  const [styles, setStyles] = useState<ImageStyle[]>(images.styles ?? []);
  const [draft, setDraft] = useState<ImageStyle | null>(null);
  useEffect(() => {
    api.get<ImageChoices>('/images/choices').then((found) => setStyles(found.styles)).catch(() => undefined);
  }, [images]);

  const isNew = draft !== null && !styles.some(({ id }) => id === draft.id);
  const store = async () => {
    if (!draft) return;
    const kept = { ...draft, name: draft.name.trim() };
    await change({ styles: isNew ? [...styles, kept] : styles.map((one) => (one.id === kept.id ? kept : one)) });
    setDraft(null);
  };
  const remove = (id: string) =>
    change({
      styles: styles.filter((one) => one.id !== id),
      ...(images.style === id ? { style: '' } : {}),
    });

  const line = (name: 'words' | 'sentence' | 'avoid', title: string, example: string) =>
    draft && (
      <label className="block space-y-1.5">
        <span className="block text-sm font-medium">{title}</span>
        <textarea
          className="field resize-y"
          rows={2}
          maxLength={2000}
          value={draft[name]}
          placeholder={`Such as: ${example}`}
          onChange={(event) => setDraft({ ...draft, [name]: event.target.value })}
        />
      </label>
    );
  const editor = draft && (
    <form
      className="space-y-4 rounded-lg border p-3"
      onSubmit={(event) => {
        event.preventDefault();
        void store();
      }}
    >
      <label className="block space-y-1.5">
        <span className="block text-sm font-medium">Name</span>
        <input
          autoFocus
          required
          className="field"
          maxLength={60}
          value={draft.name}
          onChange={(event) => setDraft({ ...draft, name: event.target.value })}
        />
      </label>
      {line('words', 'Key words', 'charcoal sketch, rough paper, high contrast')}
      {line('sentence', 'As a sentence', 'A charcoal sketch on rough paper, with high contrast.')}
      {line('avoid', 'What to avoid', 'color, photo')}
      <p className="text-xs text-muted">
        The app sends the key words or the sentence, whichever the image model understands. If you
        fill in only one, it is used for all of them.
      </p>
      <div className="flex justify-end gap-2">
        <button type="button" className="btn-plain" onClick={() => setDraft(null)}>
          Cancel
        </button>
        <button
          className="btn bg-accent text-on-accent enabled:hover:opacity-90 disabled:opacity-50"
          disabled={!draft.name.trim() || !(draft.words.trim() || draft.sentence.trim())}
        >
          Save style
        </button>
      </div>
    </form>
  );

  return (
    <div className="space-y-3">
      <label className="block space-y-1.5">
        <span className="block text-sm font-medium">Style of new pictures</span>
        <select
          className="field"
          value={styles.some(({ id }) => id === images.style) ? images.style : ''}
          onChange={(event) => void change({ style: event.target.value })}
        >
          <option value="">None</option>
          {styles.map(({ id, name }) => (
            <option key={id} value={id}>
              {name}
            </option>
          ))}
        </select>
        <span className="block text-xs text-muted">
          You can choose another one for each picture. A chat keeps the one you used last.
        </span>
      </label>
      <details className="rounded-lg border px-3 py-2">
        <summary className="cursor-pointer text-sm">Edit the styles</summary>
        <div className="space-y-2 py-3">
          <ul className="space-y-2" aria-label="Styles">
            {styles.map((style) =>
              draft?.id === style.id ? (
                <li key={style.id}>{editor}</li>
              ) : (
                <li key={style.id} className="flex items-center gap-2">
                  <span className="min-w-0 flex-1">
                    <span className="block text-sm">{style.name}</span>
                    <span className="block truncate text-xs text-muted">{style.words || style.sentence}</span>
                  </span>
                  <button type="button" className="btn-icon" aria-label={`Edit ${style.name}`} title="Edit" onClick={() => setDraft(style)}>
                    <Pencil className="size-4" />
                  </button>
                  <button type="button" className="btn-icon" aria-label={`Delete ${style.name}`} title="Delete" onClick={() => void remove(style.id)}>
                    <Trash2 className="size-4" />
                  </button>
                </li>
              ),
            )}
          </ul>
          {isNew && editor}
          {!draft && (
            <div className="flex flex-wrap gap-2 pt-1">
              <button
                type="button"
                className="btn-plain"
                onClick={() => setDraft({ id: crypto.randomUUID(), name: '', words: '', sentence: '', avoid: '' })}
              >
                <Plus className="size-4" /> New style
              </button>
            </div>
          )}
        </div>
      </details>
    </div>
  );
}
