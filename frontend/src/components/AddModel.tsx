import { useRef, useState } from 'react';
import { FilePlus, X } from 'lucide-react';
import { addModelFile, errorText } from '@/utils/api';
import { formatSize } from '@/utils/format';
import { ProgressBar } from './ProgressBar';

/** Copy model files that are on the PC already into the models folder. */
export function AddModel({ onAdded }: { onAdded: () => Promise<void> }) {
  const [progress, setProgress] = useState<{ name: string; sent: number; total: number } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const picker = useRef<HTMLInputElement>(null);
  const abort = useRef<AbortController | null>(null);

  const add = async (files: File[]) => {
    if (!files.length) return;
    const controller = new AbortController();
    abort.current = controller;
    setError(null);
    // A model can have several parts, and a file that lets it see pictures.
    const model = (files.find((file) => !/mmproj/i.test(file.name)) ?? files[0]).name;
    const total = files.reduce((sum, file) => sum + file.size, 0);
    let before = 0;
    try {
      for (const file of files) {
        if (controller.signal.aborted) break;
        const start = before;
        setProgress({ name: file.name, sent: start, total });
        await addModelFile(
          file,
          model,
          (sent) => setProgress({ name: file.name, sent: start + sent, total }),
          controller.signal,
        );
        before += file.size;
      }
    } catch (caught) {
      setError(errorText(caught));
    }
    setProgress(null);
    await onAdded().catch(() => undefined);
  };

  return (
    <div>
      <input
        ref={picker}
        type="file"
        accept=".gguf"
        multiple
        hidden
        onChange={(event) => {
          void add([...(event.target.files ?? [])]);
          event.target.value = '';
        }}
      />
      {progress ? (
        <div className="space-y-2 rounded-xl border bg-raised p-4 text-sm">
          <div className="flex items-center gap-2">
            <span className="min-w-0 flex-1 truncate">Copying {progress.name}</span>
            <span className="text-xs text-muted">
              {formatSize(progress.sent)} of {formatSize(progress.total)}
            </span>
            <button className="btn-icon size-7" aria-label="Cancel" title="Cancel" onClick={() => abort.current?.abort()}>
              <X className="size-4" />
            </button>
          </div>
          <ProgressBar value={progress.sent} total={progress.total} label={`Copying ${progress.name}`} />
        </div>
      ) : (
        <button
          className="btn-plain"
          title="Copies a .gguf file from this PC. For a model in several files, choose all of them together."
          onClick={() => picker.current?.click()}
        >
          <FilePlus className="size-4" /> Add a model file
        </button>
      )}
      {error && (
        <p role="alert" className="mt-2 text-sm text-bad">
          {error}
        </p>
      )}
    </div>
  );
}
