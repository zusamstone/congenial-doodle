import { useEffect, useState } from 'react';
import { Eye, MessageCircle, SlidersHorizontal, Trash2 } from 'lucide-react';
import { Link, useNavigate } from 'react-router-dom';
import { AddModel } from '@/components/AddModel';
import { ConfirmDialog } from '@/components/ConfirmDialog';
import { Downloads } from '@/components/Downloads';
import { EmptyState } from '@/components/EmptyState';
import { FitBadge } from '@/components/FitBadge';
import { ModelSettings } from '@/components/ModelSettings';
import { useApp } from '@/state/app';
import type { LocalModel } from '@/types';
import { api, encodePath, errorText } from '@/utils/api';
import { formatSize } from '@/utils/format';

export function LibraryPage() {
  const { models, engine, refreshModels, loadModel } = useApp();
  const [deleting, setDeleting] = useState<LocalModel | null>(null);
  const [adjusting, setAdjusting] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const navigate = useNavigate();
  const total = models.reduce((sum, model) => sum + model.size, 0);
  const busy = engine?.status === 'loading' || engine?.status === 'installing';

  useEffect(() => {
    refreshModels().catch(() => undefined);
  }, [refreshModels]);

  const remove = async (model: LocalModel) => {
    setDeleting(null);
    setError(null);
    try {
      await api.delete(`/models/${encodePath(model.id)}`);
      await refreshModels();
    } catch (caught) {
      setError(errorText(caught));
    }
  };

  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto max-w-3xl space-y-4 px-5 pt-3 pb-10">
        <div className="flex items-baseline justify-between">
          <h1 className="text-xl font-semibold">My models</h1>
          {total > 0 && <span className="text-sm text-muted">{formatSize(total)} on disk</span>}
        </div>
        <Downloads />
        <AddModel onAdded={refreshModels} />
        {error && (
          <p role="alert" className="text-sm text-bad">
            {error}
          </p>
        )}
        {models.length === 0 ? (
          <div className="card">
            <EmptyState mood="asleep" title="You haven't downloaded a model yet.">
              <p>A model is the part that answers you. It stays on this PC, and so do your chats.</p>
              <Link className="btn-primary mt-4" to="/discover">
                Find models
              </Link>
            </EmptyState>
          </div>
        ) : (
          <ul className="card divide-y">
            {models.map((model) => (
              <li key={model.id} className="flex flex-wrap items-center gap-3 p-4">
                <div className="min-w-60 flex-1">
                  <p className="font-medium break-all">{model.name}</p>
                  <p className="mt-0.5 flex items-center gap-3 text-xs text-muted">
                    {model.outside ? `Runs in ${model.outside}, which keeps its files` : formatSize(model.size)}
                    {model.quant && <span>{model.quant}</span>}
                    {model.from_lm_studio && <span>From LM Studio</span>}
                    {model.pictures && (
                      <span className="flex items-center gap-1">
                        <Eye className="size-3.5" aria-hidden="true" /> Pictures
                      </span>
                    )}
                  </p>
                  {model.path && (
                    <p className="mt-0.5 text-xs break-all text-muted select-text">{model.path}</p>
                  )}
                </div>
                <div className="ml-auto flex items-center gap-2">
                  {!model.outside && <FitBadge model={model} />}
                  <button
                    className="btn-plain"
                    disabled={busy}
                    onClick={() => {
                      loadModel(model.id).catch(() => undefined);
                      navigate('/');
                    }}
                  >
                    <MessageCircle className="size-4" /> Chat
                  </button>
                  {!model.outside && <button
                    className="btn-icon"
                    aria-label={`Settings for ${model.name}`}
                    title="Settings"
                    onClick={() => setAdjusting(model.id)}
                  >
                    <SlidersHorizontal className="size-4" />
                  </button>}
                  {!model.from_lm_studio && !model.outside && <button
                    className="btn-icon"
                    aria-label={`Delete ${model.name}`}
                    title="Delete"
                    onClick={() => setDeleting(model)}
                  >
                    <Trash2 className="size-4" />
                  </button>}
                </div>
              </li>
            ))}
          </ul>
        )}
      </div>
      {adjusting && <ModelSettings id={adjusting} onClose={() => setAdjusting(null)} />}
      {deleting && (
        <ConfirmDialog
          title="Delete model?"
          message={`${deleting.name} (${formatSize(deleting.size)}) will be deleted from this PC${deleting.path ? `, from ${deleting.path}` : ''}. You can download it again.`}
          confirm="Delete"
          onConfirm={() => void remove(deleting)}
          onCancel={() => setDeleting(null)}
        />
      )}
    </div>
  );
}
