import { useEffect, useState } from 'react';
import clsx from 'clsx';
import { ArrowLeft, Download, ExternalLink } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { useApp } from '@/state/app';
import type { HubModelDetails, Variant } from '@/types';
import { ABILITIES } from '@/utils/abilities';
import { api, encodePath, errorText } from '@/utils/api';
import { describeMemory, formatAgo, formatCount, formatParams, formatSize } from '@/utils/format';
import { FitBadge } from './FitBadge';

export function ModelDetails({ id, onClose }: { id: string; onClose: () => void }) {
  const { models, downloads, refreshDownloads, loadModel } = useApp();
  const [details, setDetails] = useState<HubModelDetails | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [showAll, setShowAll] = useState(false);
  const navigate = useNavigate();

  useEffect(() => {
    const controller = new AbortController();
    api
      .get<HubModelDetails>(`/hub/models/${encodePath(id)}`, controller.signal)
      .then(setDetails)
      .catch((caught) => !controller.signal.aborted && setError(errorText(caught)));
    return () => controller.abort();
  }, [id]);

  const start = async (variant: Variant) => {
    setError(null);
    try {
      await api.post('/hub/downloads', { repo_id: id, variant: variant.name });
      await refreshDownloads();
    } catch (caught) {
      setError(errorText(caught));
    }
  };

  const action = (variant: Variant) => {
    const active = downloads.some(
      (d) =>
        d.repo_id === id &&
        d.variant === variant.name &&
        ['queued', 'downloading', 'verifying'].includes(d.status),
    );
    const path = `${id}/${variant.files[0].path}`;
    const local =
      models.find((model) => model.id === path) ??
      models.find((model) => !model.from_lm_studio && model.id.endsWith(`:/${path}`)) ??
      models.find((model) => model.id.endsWith(`:/${path}`));
    if (local) {
      // Downloaded before the app fetched the part for pictures. Only that is missing.
      const blind = !local.from_lm_studio && !local.pictures && variant.files.some((file) => /mmproj/i.test(file.path));
      return (
        <div className="flex gap-2">
          {blind && (
            <button className="btn-plain" disabled={active} onClick={() => void start(variant)}>
              <Download className="size-4" /> Add pictures
            </button>
          )}
          <button
            className="btn-plain"
            onClick={() => {
              loadModel(local.id).catch(() => undefined);
              navigate('/');
            }}
          >
            Chat
          </button>
        </div>
      );
    }
    return (
      <button
        className={variant.recommended ? 'btn-primary' : 'btn-plain'}
        disabled={active}
        aria-label={`Download ${variant.quant ?? variant.name}`}
        onClick={() => void start(variant)}
      >
        <Download className="size-4" /> {active ? 'Downloading' : 'Download'}
      </button>
    );
  };

  const fitting = details?.variants.filter((v) => v.fit !== 'too_big') ?? [];
  const hidden = (details?.variants.length ?? 0) - fitting.length;
  // The recommended version comes first. The rest stay ordered by size.
  const listed = [...((showAll ? details?.variants : fitting) ?? [])].sort(
    (a, b) => Number(b.recommended) - Number(a.recommended),
  );

  return (
    <div className="space-y-5 p-5">
      <button className="btn-plain lg:hidden" onClick={onClose}>
        <ArrowLeft className="size-4" /> Back to results
      </button>
      <div>
        <h2 className="text-lg font-semibold break-words">{id.split('/')[1]}</h2>
        <p className="text-sm text-muted">by {id.split('/')[0]}</p>
      </div>
      {error && (
        <p role="alert" className="text-sm text-bad">
          {error}
        </p>
      )}
      {!details && !error && <p className="text-sm text-muted">Loading</p>}
      {details && (
        <>
          <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-1.5 text-sm [&>dt]:text-muted">
            {details.params && (
              <>
                <dt>Size</dt>
                <dd>{formatParams(details.params)} parameters</dd>
              </>
            )}
            {details.context_length && (
              <>
                <dt>Longest context</dt>
                <dd>{details.context_length.toLocaleString('en')} tokens</dd>
              </>
            )}
            <dt>Downloads</dt>
            <dd>{formatCount(details.downloads)} last month</dd>
            {details.updated_at && (
              <>
                <dt>Updated</dt>
                <dd>{formatAgo(details.updated_at)}</dd>
              </>
            )}
            {details.license && (
              <>
                <dt>License</dt>
                <dd>{details.license}</dd>
              </>
            )}
          </dl>
          <a
            className="inline-flex items-center gap-1.5 text-sm text-accent hover:underline"
            href={details.url}
            target="_blank"
            rel="noreferrer"
          >
            Read about it on Hugging Face <ExternalLink className="size-3.5" />
          </a>
          {details.abilities.length > 0 && (
            <section>
              <h3 className="font-medium">What it can do</h3>
              <ul className="mt-2 space-y-2.5 text-sm">
                {ABILITIES.filter((ability) => details.abilities.includes(ability.value)).map(
                  ({ value, label, about, works, icon: Icon }) => (
                    <li key={value} className="flex gap-2.5">
                      <Icon className={clsx('mt-0.5 size-4 shrink-0', works ? 'text-accent' : 'text-muted')} aria-hidden="true" />
                      <div>
                        <p className="font-medium">
                          {label}
                          {!works && <span className="ml-2 text-xs font-normal text-muted">Not in chats here yet</span>}
                        </p>
                        <p className="text-muted">{about}</p>
                      </div>
                    </li>
                  ),
                )}
              </ul>
            </section>
          )}
          <section>
            <h3 className="font-medium">Versions</h3>
            <p className="mt-0.5 text-sm text-muted">
              Bigger versions of the same model answer slightly better and need more memory.
            </p>
            {details.fit === 'too_big' && (
              <p className="mt-2 rounded-lg bg-warn/12 p-3 text-sm">
                {fitting.length
                  ? 'Only versions that are too compressed to answer well fit this PC. A smaller model is a better choice.'
                  : 'No version fits this PC. Look for a smaller model.'}
              </p>
            )}
            <ul className="mt-3 divide-y rounded-xl border bg-raised">
              {listed.map((variant) => (
                <li key={variant.name} className="flex flex-wrap items-center gap-x-3 gap-y-2 p-3">
                  <div className="min-w-40 flex-1">
                    <p className="text-sm font-medium break-all">
                      {variant.quant ?? variant.name}
                      {variant.recommended && (
                        <span className="ml-2 inline-block text-xs font-medium whitespace-nowrap text-accent">Suggested for this PC</span>
                      )}
                    </p>
                    <p className="text-xs text-muted">
                      {formatSize(variant.size)} to download
                      {variant.size > 0 && `, needs ${describeMemory(variant.gpu_memory, variant.ram_memory)}`}
                    </p>
                  </div>
                  <FitBadge model={variant} />
                  {action(variant)}
                </li>
              ))}
              {listed.length === 0 && (
                <li className="p-3 text-sm text-muted">
                  {hidden ? 'Every version is too big.' : 'This model has no files the app can run.'}
                </li>
              )}
            </ul>
            {hidden > 0 && (
              <button className="mt-2 text-sm text-accent hover:underline" onClick={() => setShowAll(!showAll)}>
                {showAll ? 'Hide versions that are too big' : `Show ${hidden} more that ${hidden === 1 ? 'is' : 'are'} too big`}
              </button>
            )}
          </section>
        </>
      )}
    </div>
  );
}
