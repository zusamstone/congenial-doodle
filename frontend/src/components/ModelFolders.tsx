import { useState } from 'react';
import { FolderPlus, X } from 'lucide-react';
import type { ModelFolder, Settings } from '@/types';
import { errorText } from '@/utils/api';
import { formatSize } from '@/utils/format';

const space = (folder: ModelFolder) =>
  folder.free === null ? 'not found right now' : `${formatSize(folder.free)} free`;

/** More folders with models, such as on another drive, and which one gets new models. */
export function ModelFolders({ settings, apply }: {
  settings: Settings;
  /** Stores the changes, or throws the reason why not. */
  apply: (changes: Partial<Settings>) => Promise<void>;
}) {
  const [text, setText] = useState('');
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const folders = settings.folders ?? [];
  const added = settings.model_folders ?? [];

  const run = async (changes: Partial<Settings>, then?: () => void) => {
    setBusy(true);
    setProblem(null);
    try {
      await apply(changes);
      then?.();
    } catch (caught) {
      setProblem(errorText(caught));
    }
    setBusy(false);
  };

  return (
    <>
      <div className="space-y-1.5">
        <h3 className="text-sm font-medium">More folders with models</h3>
        {folders.length > 1 && (
          <ul className="divide-y rounded-xl border bg-panel">
            {folders.filter((folder) => !folder.main).map((folder) => (
              <li key={folder.path} className="flex items-center gap-3 py-2 pr-2 pl-3">
                <div className="min-w-0 flex-1">
                  <p className="text-sm break-all">{folder.path}</p>
                  <p className={folder.found ? 'text-xs text-muted' : 'text-xs text-warn'}>
                    {folder.found
                      ? space(folder)
                      : 'Not found. Its models come back when the drive is connected.'}
                  </p>
                </div>
                <button
                  type="button"
                  className="btn-icon"
                  aria-label={`Stop using ${folder.path}`}
                  title="Stop using this folder. Its files stay."
                  disabled={busy}
                  onClick={() => void run({ model_folders: added.filter((path) => path !== folder.path) })}
                >
                  <X className="size-4" />
                </button>
              </li>
            ))}
          </ul>
        )}
        <form
          className="flex flex-wrap gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            if (text.trim() && !busy) {
              void run({ model_folders: [...added, text.trim()] }, () => setText(''));
            }
          }}
        >
          <input
            className="field min-w-0 flex-1"
            aria-label="Add a folder"
            aria-describedby="more-folders-hint"
            placeholder="D:\Models"
            value={text}
            onChange={(event) => setText(event.target.value)}
          />
          <button className="btn-plain" disabled={busy || !text.trim()}>
            <FolderPlus className="size-4" /> Add folder
          </button>
        </form>
        {problem && (
          <p role="alert" className="text-sm text-bad">
            {problem}
          </p>
        )}
        <p id="more-folders-hint" className="text-xs text-muted">
          Such as one on another drive. Every .gguf model in it, and in the folders inside it, shows
          up under My models. Removing a folder here deletes nothing.
        </p>
      </div>
      {folders.length > 1 && (
        <label className="block space-y-1.5">
          <span className="block text-sm font-medium">Put new models in</span>
          <select
            className="field"
            disabled={busy}
            value={settings.download_dir ?? ''}
            onChange={(event) => void run({ download_dir: event.target.value || null })}
          >
            {folders.map((folder) => (
              <option key={folder.path} value={folder.main ? '' : folder.path}>
                {folder.path} ({space(folder)})
              </option>
            ))}
          </select>
          <span className="block text-xs text-muted">
            For downloads and model files you add. Models you have already stay where they are.
          </span>
        </label>
      )}
    </>
  );
}
