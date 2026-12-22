import { X } from 'lucide-react';
import { useApp } from '@/state/app';
import type { Download } from '@/types';
import { api } from '@/utils/api';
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
    case 'error':
      return download.error ?? 'The download failed.';
    default: {
      const left = formatTimeLeft(download.total - download.received, download.speed);
      const amount = `${formatSize(download.received)} of ${formatSize(download.total)}`;
      return download.speed ? `${amount}, ${formatSize(download.speed)}/s, ${left}` : amount;
    }
  }
}

export function Downloads() {
  const { downloads, refreshDownloads } = useApp();
  if (downloads.length === 0) return null;
  const cancel = async (id: string) => {
    await api.delete(`/hub/downloads/${id}`).catch(() => undefined);
    await refreshDownloads();
  };
  return (
    <section aria-label="Downloads" className="space-y-2">
      {downloads.map((download) => (
        <div key={download.id} className="rounded-xl border bg-raised p-3">
          <div className="flex items-center gap-2">
            <span className="min-w-0 flex-1 truncate text-sm font-medium">{modelName(download.variant)}</span>
            <button
              className="btn-icon size-7"
              aria-label={download.status === 'done' ? 'Dismiss' : 'Cancel download'}
              title={download.status === 'done' ? 'Dismiss' : 'Cancel. You can continue later.'}
              onClick={() => void cancel(download.id)}
            >
              <X className="size-4" />
            </button>
          </div>
          {['downloading', 'verifying', 'queued'].includes(download.status) && (
            <div className="my-1.5">
              <ProgressBar value={download.received} total={download.total} label={`Downloading ${download.variant}`} />
            </div>
          )}
          <p className={download.status === 'error' ? 'text-xs text-bad' : 'text-xs text-muted'}>
            {describe(download)}
          </p>
        </div>
      ))}
    </section>
  );
}
