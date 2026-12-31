import type { ImageAppState } from '@/types';

/** Models in ComfyUI that come without a text encoder and VAE, and what is missing. */
export function SeparateModels({ models }: { models: ImageAppState['separate'] }) {
  if (!models.length) return null;
  return (
    <div className="space-y-1.5">
      <p className="text-sm font-medium">Models that need more files</p>
      <ul className="space-y-2 text-xs">
        {models.map(({ model, family, missing }) => (
          <li key={model} className="rounded-lg border px-3 py-2">
            <p className="break-all">
              {model} <span className="text-muted">({family})</span>
            </p>
            {missing.length ? (
              <ul className="space-y-1 pt-1 text-warn">
                {missing.map(({ what, file, folder, url }) => (
                  <li key={file}>
                    No {what} found. Put{' '}
                    <a className="break-all underline" href={url} target="_blank" rel="noreferrer">
                      {file}
                    </a>{' '}
                    in ComfyUI&apos;s folder <code>models/{folder}</code>.
                  </li>
                ))}
              </ul>
            ) : (
              <p className="pt-1 text-good">
                All its files are there. Make a picture with it in ComfyUI, and take that workflow over
                above.
              </p>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

/** What is unusual about the person's own workflow. It is used as it is. */
export function WorkflowNotes({ app }: { app: ImageAppState }) {
  if (!app.lost.length && !app.differences.length) return null;
  return (
    <ul className="space-y-1 text-xs text-warn">
      {app.lost.map((file) => (
        <li key={file}>
          This workflow needs <span className="break-all">models/{file}</span>, which isn&apos;t there
          anymore.
        </li>
      ))}
      {app.differences.map((difference) => (
        <li key={difference}>{difference}</li>
      ))}
      {app.differences.length > 0 && app.source && (
        <li className="text-muted">
          Your workflow is used as it is. The numbers are from{' '}
          <a className="underline" href={app.source} target="_blank" rel="noreferrer">
            {app.by_maker ? 'the maker of the model' : 'ComfyUI\'s example'}
          </a>
          .
        </li>
      )}
    </ul>
  );
}
