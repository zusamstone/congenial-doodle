import { useEffect, useState } from 'react';
import { useApp } from '@/state/app';
import type { GuessHelper, ModelSettingsInfo } from '@/types';
import { api, errorText } from '@/utils/api';
import { formatSize } from '@/utils/format';
import { ProgressBar } from './ProgressBar';
import { SwitchRow } from './SettingControls';

/** Turns guessing ahead on, for models that can, and downloads the file that some need for it. */
export function GuessAhead({ id, info, checked, onChange, onDownloaded }: {
  id: string;
  info: ModelSettingsInfo;
  checked: boolean;
  onChange: (checked: boolean) => void;
  onDownloaded: () => void;
}) {
  const { downloads, refreshDownloads } = useApp();
  const [helper, setHelper] = useState<GuessHelper | null>(null);
  const [error, setError] = useState<string | null>(null);
  const missing = !info.guesser;

  useEffect(() => {
    if (!missing) return;
    const controller = new AbortController();
    // Without an answer, such as without a connection, there is nothing to offer.
    api
      .get<GuessHelper | null>(`/models/settings/helper?${new URLSearchParams({ model: id })}`, controller.signal)
      .then(setHelper)
      .catch(() => undefined);
    return () => controller.abort();
  }, [id, missing]);

  const download = helper && downloads.find((one) => one.repo_id === helper.repo_id && one.variant === helper.variant);
  const done = download?.status === 'done';
  useEffect(() => {
    if (done && missing) onDownloaded();
    // Only when the download ends, not each time the panel draws itself again
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [done, missing]);

  if (missing && !helper && !checked) return null;
  const active = download && ['queued', 'downloading', 'verifying'].includes(download.status);
  const start = async () => {
    setError(null);
    try {
      await api.post('/hub/downloads', { repo_id: helper?.repo_id, variant: helper?.variant, model: id });
      await refreshDownloads();
    } catch (caught) {
      setError(errorText(caught));
    }
  };
  const failed = error ?? (download?.status === 'error' ? download.error : null);
  return (
    <div className="space-y-1">
      <SwitchRow
        title="Guess ahead to write faster"
        yours={checked}
        info={
          <>
            <p>
              A small helper guesses the next words and the model checks them. The answers stay as good. It
              takes graphics memory, so a long conversation may no longer fit.
            </p>
            <p>It can also make replies slower, depending on the PC and the model. "Test speed" below tells you.</p>
          </>
        }
        checked={checked}
        disabled={!checked && (missing || info.engine_guesses === false)}
        onChange={onChange}
      />
      {info.engine_guesses === false && (
        <p className="text-xs text-warn">The engine is too old for this. Update it in Settings.</p>
      )}
      {missing && !helper && <p className="text-xs text-warn">The helper file is missing, so this does nothing now.</p>}
      {missing && helper && !active && !done && (
        <div className="flex items-center justify-between gap-3">
          <p className="text-xs text-muted">Needs an extra file for this model, {formatSize(helper.size)}.</p>
          <button type="button" className="btn-plain" onClick={() => void start()}>
            {download?.status === 'paused' ? 'Continue' : 'Download'}
          </button>
        </div>
      )}
      {missing && active && (
        <div className="space-y-1">
          <ProgressBar value={download.received} total={download.total} label="Downloading the helper file" />
          <p className="text-xs text-muted">
            {download.status === 'verifying'
              ? 'Checking the file'
              : `${formatSize(download.received)} of ${formatSize(download.total)}`}
          </p>
        </div>
      )}
      {failed && (
        <p role="alert" className="text-xs text-bad">
          {failed}
        </p>
      )}
    </div>
  );
}
