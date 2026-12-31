import { useState } from 'react';
import { Pause, X } from 'lucide-react';
import { useApp } from '@/state/app';
import type { Download } from '@/types';
import { api, errorText } from '@/utils/api';
import { formatSize, formatTimeLeft, modelName } from '@/utils/format';
import { ProgressBar } from './ProgressBar';

function describe(download: Download): string {
  switch (download.status) {
    case 'queued':
      return 'Waiting for the download before it';
    case 'verifying':
      return 'Checking the file';
    case 'done':
      return 'Downloaded';
    case 'paused':
      return `Stopped at ${formatSize(download.received)} of ${formatSize(download.total)}`;
    case 'error':
      return download.error ?? 'The download failed.';
    default: {
      const left = formatTimeLeft(download.total - download.received, download.speed);
      const amount = `${formatSize(download.received)} of ${formatSize(download.total)}`;
      return download.speed ? `${amount}, ${formatSize(download.speed)}/s, ${left}` : amount;
    }
  }
}

export function Item({ download }: { download: Download }) {
  const { refreshDownloads } = useApp();
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const active = ['downloading', 'verifying', 'queued'].includes(download.status);
  const unfinished = download.status === 'paused' || download.status === 'error';

  const run = async (action: () => Promise<unknown>) => {
    setBusy(true);
    setProblem(null);
    try {
      await action();
    } catch (caught) {
      setProblem(errorText(caught));
    }
    await refreshDownloads().catch(() => undefined);
    setBusy(false);
  };
  const path = `/hub/downloads/${download.id}`;
  const name = modelName(download.variant);

  return (
    <div className="rounded-xl border bg-raised p-3">
      <div className="flex items-center gap-2">
        <span className="min-w-0 flex-1 truncate text-sm font-medium">{name}</span>
        {active && (
          <button
            className="btn-icon size-7"
            aria-label={`Stop downloading ${name}`}
            title="Stop. You can continue later."
            disabled={busy}
            onClick={() => void run(() => api.post(`${path}/pause`))}
          >
            <Pause className="size-4" />
          </button>
        )}
        {download.status === 'done' && (
          <button
            className="btn-icon size-7"
            aria-label="Dismiss"
            title="Dismiss"
            onClick={() => void run(() => api.delete(path))}
          >
            <X className="size-4" />
          </button>
        )}
      </div>
      {active && (
        <div className="my-1.5">
          <ProgressBar value={download.received} total={download.total} label={`Downloading ${download.variant}`} />
        </div>
      )}
      <p className={problem || download.status === 'error' ? 'text-xs text-bad' : 'text-xs text-muted'}>
        {problem ?? describe(download)}
      </p>
      {unfinished && (
        <div className="mt-2 flex gap-2">
          <button
            className="btn-plain"
            disabled={busy}
            onClick={() =>
              void run(() =>
                api.post('/hub/downloads', { repo_id: download.repo_id, variant: download.variant }),
              )
            }
          >
            {download.status === 'error' ? 'Try again' : 'Continue'}
          </button>
          <button
            className="btn-plain"
            title="Deletes what is there of it"
            disabled={busy}
            onClick={() => void run(() => api.delete(path))}
          >
            Remove
          </button>
        </div>
      )}
    </div>
  );
}

export function Downloads() {
  const { downloads } = useApp();
  if (downloads.length === 0) return null;
  return (
    <section aria-label="Downloads" className="space-y-2">
      {downloads.map((download) => (
        <Item key={download.id} download={download} />
      ))}
    </section>
  );
}
