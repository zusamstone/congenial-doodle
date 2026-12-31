import { useCallback, useEffect, useState } from 'react';
import { Check, Download as DownloadIcon, Trash2 } from 'lucide-react';
import { useApp } from '@/state/app';
import type { BuiltInImagesState, ImageModel, ImageSettings } from '@/types';
import { api, errorText } from '@/utils/api';
import { formatMemory, formatSize } from '@/utils/format';
import { ConfirmDialog } from './ConfirmDialog';
import { Item } from './Downloads';
import { PictureFitBadge } from './FitBadge';
import { ProgressBar } from './ProgressBar';

const DOWNLOAD = 'image-model';

/** What a picture takes, in a sentence. */
function memory({ fit, gpu_memory, ram_memory }: ImageModel): string {
  if (fit === 'gpu') return `Uses up to about ${formatMemory(gpu_memory)} of graphics memory.`;
  if (fit === 'partial') return 'Bigger than your graphics card can hold, so parts of it wait in system memory.';
  return `Needs about ${formatMemory(ram_memory)} of system memory.`;
}

interface Props {
  busy: boolean;
  change: (changes: Partial<ImageSettings>) => Promise<void>;
  /** Called when a model arrived or left. */
  onModels: () => Promise<void>;
}

/** The models of the built-in image generator: which are there, which fit, and which is used. */
export function BuiltInImages({ busy, change, onModels }: Props) {
  const { downloads, refreshDownloads } = useApp();
  const [state, setState] = useState<BuiltInImagesState | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [leaving, setLeaving] = useState<ImageModel | null>(null);
  const [asking, setAsking] = useState(false);

  const look = useCallback(async () => setState(await api.get<BuiltInImagesState>('/images/built-in')), []);
  const mine = downloads.filter(({ repo_id }) => repo_id === DOWNLOAD);
  // Whatever happens to a download changes which models are there.
  const news = mine.map(({ variant, status }) => `${variant} ${status}`).join();
  useEffect(() => {
    api
      .get<BuiltInImagesState>('/images/built-in')
      .then((found) => {
        setState(found);
        return onModels();
      })
      .catch((error) => setProblem(errorText(error)));
    // Only the news count, not a new function after every change of a setting.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [news]);

  const installing = state?.engine.status === 'installing';
  useEffect(() => {
    if (!installing) return;
    const timer = window.setInterval(() => void look().catch(() => undefined), 1000);
    return () => window.clearInterval(timer);
  }, [installing, look]);

  const run = async (work: () => Promise<unknown>) => {
    setAsking(true);
    setProblem(null);
    try {
      await work();
      await look();
    } catch (error) {
      setProblem(errorText(error));
    } finally {
      setAsking(false);
    }
  };
  const download = (model: ImageModel) =>
    run(async () => {
      await api.post('/hub/downloads', { repo_id: DOWNLOAD, variant: model.name });
      await refreshDownloads();
    });
  const remove = (model: ImageModel) =>
    run(async () => {
      await api.delete(`/images/built-in/models/${model.id}`);
      await onModels();
    });
  // Numbers that were chosen for one model are wrong for the next.
  const use = async (model: ImageModel) => {
    await change({ built_in_model: model.id, width: null, height: null, steps: null, guidance: null });
    await look();
  };

  if (!state) return problem ? <p role="alert" className="text-sm text-bad">{problem}</p> : null;
  const { engine, models, recommended, chosen, folder } = state;
  return (
    <div className="space-y-3">
      <p className="text-sm font-medium">Image models</p>
      <ul className="space-y-2">
        {models.map((model) => {
          const loading = mine.find((one) => one.variant === model.name && one.status !== 'done');
          const used = model.id === chosen;
          return (
            <li key={model.id} aria-label={model.name} className={`rounded-xl border p-3 ${used ? 'border-accent' : ''}`}>
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                <span className="text-sm font-medium">{model.name}</span>
                {!model.problem && <PictureFitBadge fit={model.fit} />}
                {model.id === recommended && (
                  <span className="rounded-md bg-accent/12 px-1.5 py-0.5 text-xs font-medium text-accent">
                    Recommended for this PC
                  </span>
                )}
              </div>
              <p className={`mt-1 text-xs ${model.problem ? 'text-bad' : 'text-muted'}`}>
                {model.problem ?? `${model.about} ${model.own ? '' : memory(model)}`}
              </p>
              {model.page && (
                <p className="mt-0.5 text-xs text-muted">
                  {formatSize(model.size)}, license {model.license}.{' '}
                  <a className="underline" href={model.page} target="_blank" rel="noreferrer">
                    About this model
                  </a>
                </p>
              )}
              {loading ? (
                <div className="mt-2">
                  <Item download={loading} />
                </div>
              ) : (
                <div className="mt-2 flex flex-wrap items-center gap-2 empty:hidden">
                  {!model.downloaded && (
                    <button
                      type="button"
                      className={model.id === recommended ? 'btn-primary' : 'btn-plain'}
                      disabled={asking}
                      aria-label={`Download ${model.name}`}
                      onClick={() => void download(model)}
                    >
                      <DownloadIcon className="size-4" /> Download {formatSize(model.to_download)}
                    </button>
                  )}
                  {used && (
                    <span className="inline-flex items-center gap-1 text-xs font-medium text-good">
                      <Check className="size-4" aria-hidden="true" /> Makes your pictures
                    </span>
                  )}
                  {model.downloaded && !used && !model.problem && (
                    <button
                      type="button"
                      className="btn-plain"
                      disabled={busy || asking}
                      aria-label={`Use ${model.name}`}
                      onClick={() => void use(model)}
                    >
                      Use this one
                    </button>
                  )}
                  {model.downloaded && !model.own && (
                    <button
                      type="button"
                      className="btn-icon size-7"
                      disabled={asking}
                      aria-label={`Delete ${model.name}`}
                      title="Delete"
                      onClick={() => setLeaving(model)}
                    >
                      <Trash2 className="size-4" />
                    </button>
                  )}
                </div>
              )}
            </li>
          );
        })}
      </ul>
      {models.some((model) => !model.downloaded && model.to_download < model.size) && (
        <p className="text-xs text-muted">Some of these share files, so another one can be a smaller download.</p>
      )}
      {problem && <p role="alert" className="text-xs text-bad">{problem}</p>}

      <div className="space-y-1.5" role="status">
        {installing && (
          <>
            <p className="text-xs text-muted">Setting up the image engine, stable-diffusion.cpp</p>
            <ProgressBar value={engine.received} total={engine.total} label="Setting up the image engine" />
          </>
        )}
        {engine.installed && (
          <p className="text-xs text-muted">
            The image engine is ready and runs on{' '}
            {engine.backend === 'CPU' ? 'the processor' : `the graphics card, with ${engine.backend}`}.
          </p>
        )}
        {engine.status === 'error' && (
          <p className="text-xs text-bad">
            {engine.error}{' '}
            <button
              type="button"
              className="underline"
              disabled={asking}
              onClick={() => void run(() => api.post('/images/built-in/set-up'))}
            >
              Try again
            </button>
          </p>
        )}
      </div>

      <details className="rounded-lg border px-3 py-2">
        <summary className="cursor-pointer text-sm">Use a model that isn't in this list</summary>
        <div className="space-y-2 py-2 text-xs text-muted">
          <p>
            Models that are one .safetensors file with everything in it work, as most of those made from
            SDXL or Stable Diffusion 1.5 do. Put the file in this folder, and look again:
          </p>
          <p className="break-all text-text select-all">{folder}</p>
          <button type="button" className="btn-plain" disabled={asking} onClick={() => void run(onModels)}>
            Look again
          </button>
        </div>
      </details>

      {leaving && (
        <ConfirmDialog
          title={`Delete ${leaving.name}?`}
          message="Its files are deleted from this PC, except those that another image model needs. You can download it again."
          confirm="Delete"
          onConfirm={() => {
            void remove(leaving);
            setLeaving(null);
          }}
          onCancel={() => setLeaving(null)}
        />
      )}
    </div>
  );
}
