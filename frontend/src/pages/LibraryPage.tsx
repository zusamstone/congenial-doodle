import { useEffect, useState } from 'react';
import { SlidersHorizontal, Trash2 } from 'lucide-react';
import { Link, useNavigate } from 'react-router-dom';
import { AddModel } from '@/components/AddModel';
import { ConfirmDialog } from '@/components/ConfirmDialog';
import { Downloads } from '@/components/Downloads';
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
          <div className="rounded-xl border border-dashed p-8 text-center text-sm text-muted">
            <p>You haven't downloaded a model yet.</p>
            <Link className="btn-primary mt-4" to="/discover">
              Find models
            </Link>
          </div>
        ) : (
          <ul className="divide-y rounded-xl border bg-raised">
            {models.map((model) => (
              <li key={model.id} className="flex flex-wrap items-center gap-3 p-4">
                <div className="min-w-48 flex-1">
                  <p className="font-medium break-all">{model.name}</p>
                  <p className="text-xs text-muted">{formatSize(model.size)}</p>
                </div>
                <FitBadge model={model} />
                <button
                  className="btn-plain"
                  disabled={busy}
                  onClick={() => {
                    loadModel(model.id).catch(() => undefined);
                    navigate('/');
                  }}
                >
                  Chat
                </button>
                <button
                  className="btn-icon"
                  aria-label={`Settings for ${model.name}`}
                  title="Settings"
                  onClick={() => setAdjusting(model.id)}
                >
                  <SlidersHorizontal className="size-4" />
                </button>
                <button
                  className="btn-icon"
                  aria-label={`Delete ${model.name}`}
                  title="Delete"
                  onClick={() => setDeleting(model)}
                >
                  <Trash2 className="size-4" />
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
      {adjusting && <ModelSettings id={adjusting} onClose={() => setAdjusting(null)} />}
      {deleting && (
        <ConfirmDialog
          title="Delete model?"
          message={`${deleting.name} (${formatSize(deleting.size)}) will be deleted from this PC. You can download it again.`}
          confirm="Delete"
          onConfirm={() => void remove(deleting)}
          onCancel={() => setDeleting(null)}
        />
      )}
    </div>
  );
}
