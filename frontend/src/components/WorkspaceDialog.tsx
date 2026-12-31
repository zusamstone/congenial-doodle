import { useEffect, useRef, useState } from 'react';
import { Check, FolderOpen, X } from 'lucide-react';
import { useApp } from '@/state/app';
import type { WorkspaceCheck } from '@/types';
import { api, errorText, streamCheck } from '@/utils/api';
import { modelName } from '@/utils/format';
import { useDialog } from './useDialog';

/** Tries the model on small tasks, since the word "tools" in its details promises little. */
function ModelCheck({ chatId }: { chatId: number | null }) {
  const { live, modelOf, ensureModel } = useApp();
  const model = modelOf(chatId);
  const [tasks, setTasks] = useState<WorkspaceCheck['tasks'] | null>(null);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const abort = useRef<AbortController | null>(null);

  useEffect(() => {
    if (!model || abort.current) return;
    let current = true;
    api
      .get<WorkspaceCheck | null>(`/workspaces/check?${new URLSearchParams({ model })}`)
      .then((last) => current && setTasks(last?.tasks ?? null))
      .catch(() => undefined);
    return () => {
      current = false;
    };
  }, [model]);
  useEffect(() => () => abort.current?.abort(), []);

  const run = async () => {
    const controller = new AbortController();
    abort.current = controller;
    setRunning(true);
    setError(null);
    setTasks([]);
    try {
      const checked = await ensureModel(chatId);
      for await (const event of streamCheck(checked, controller.signal)) {
        if (event.type === 'task') {
          setTasks((all) => [...(all ?? []), { name: event.name, passed: event.passed }]);
        } else if (event.type === 'error') setError(event.error);
      }
    } catch (caught) {
      if (!controller.signal.aborted) setError(errorText(caught));
    }
    abort.current = null;
    setRunning(false);
  };
  const passed = tasks?.filter((task) => task.passed).length ?? 0;
  return (
    <section className="mt-5 border-t pt-4">
      <h3 className="text-sm font-medium">How well does your model do this?</h3>
      <p className="mt-1 text-xs text-muted">
        {model ? modelName(model) : 'The model'} gets six small tasks in a folder made for the test.
        Your own files aren't used. This can take a few minutes.
      </p>
      {tasks && tasks.length > 0 && (
        <>
          <ul className="mt-3 space-y-1.5 text-sm" aria-live="polite">
            {tasks.map((task) => (
              <li key={task.name} className="flex items-center gap-2">
                {task.passed ? (
                  <Check className="size-4 shrink-0 text-good" aria-label="Passed" />
                ) : (
                  <X className="size-4 shrink-0 text-bad" aria-label="Failed" />
                )}
                {task.name}
              </li>
            ))}
          </ul>
          {!running && !error && (
            <p className="mt-2 text-sm font-medium">
              Passed {passed} of {tasks.length}.{' '}
              {passed === tasks.length
                ? 'Still look at every change before you keep it.'
                : passed * 2 >= tasks.length
                  ? 'Good for simple work. Look closely at every change.'
                  : 'Better choose another model for this. Larger ones usually do better.'}
            </p>
          )}
        </>
      )}
      {error && (
        <p role="alert" className="mt-2 text-sm text-bad">
          {error}
        </p>
      )}
      {running ? (
        <button className="btn-plain mt-3" onClick={() => abort.current?.abort()}>
          Stop the check
        </button>
      ) : (
        <button className="btn-plain mt-3" disabled={live?.running} onClick={() => void run()}>
          {tasks?.length ? 'Check again' : 'Check the model'}
        </button>
      )}
    </section>
  );
}

interface Props {
  chatId: number | null;
  path: string | null;
  onChoose: (path: string | null) => Promise<void>;
  onClose: () => void;
}

/** Choose the folder that the model may work in. */
export function WorkspaceDialog({ chatId, path, onChoose, onClose }: Props) {
  const dialog = useDialog();
  const [text, setText] = useState(path ?? '');
  const [canBrowse, setCanBrowse] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api
      .get<{ dialog: boolean }>('/workspaces/choosing')
      .then((answer) => setCanBrowse(answer.dialog))
      .catch(() => undefined);
  }, []);

  const choose = async (chosen: string | null) => {
    try {
      await onChoose(chosen);
      onClose();
    } catch (caught) {
      setError(errorText(caught));
    }
  };
  const browse = async () => {
    try {
      const { path: chosen } = await api.post<{ path: string | null }>('/workspaces/choose');
      if (chosen) setText(chosen);
      setError(null);
    } catch (caught) {
      setError(errorText(caught));
    }
  };
  return (
    <dialog
      ref={dialog}
      onCancel={onClose}
      aria-labelledby="workspace-title"
      className="m-auto w-full max-w-lg rounded-2xl border bg-raised p-5 text-text shadow-xl backdrop:bg-black/50"
    >
      <h2 id="workspace-title" className="font-semibold">
        Workspace for this chat
      </h2>
      <p className="mt-1 text-sm text-muted">
        Choose a folder. The model can read the files in it and propose changes. You look at every
        change, and nothing is written until you keep it. It can't delete files, run programs or go
        online.
      </p>
      <form
        className="mt-3"
        onSubmit={(event) => {
          event.preventDefault();
          void choose(text.trim() || null);
        }}
      >
        <div className="flex gap-2">
          <input
            autoFocus
            className="field"
            aria-label="Folder"
            placeholder="Such as C:\Users\You\Documents\Garden"
            value={text}
            onChange={(event) => {
              setText(event.target.value);
              setError(null);
            }}
          />
          {canBrowse && (
            <button type="button" className="btn-plain shrink-0" onClick={() => void browse()}>
              <FolderOpen className="size-4" aria-hidden="true" /> Browse
            </button>
          )}
        </div>
        <p className="mt-2 text-xs text-muted">
          Files that usually hold passwords or keys stay closed, such as .env.
        </p>
        {error && (
          <p role="alert" className="mt-2 text-sm text-bad">
            {error}
          </p>
        )}
        <div className="mt-4 flex justify-end gap-2">
          {path && (
            <button type="button" className="btn-plain mr-auto" onClick={() => void choose(null)}>
              Work without files
            </button>
          )}
          <button type="button" className="btn-plain" onClick={onClose}>
            Cancel
          </button>
          <button className="btn-primary" disabled={!text.trim()}>
            Use this folder
          </button>
        </div>
      </form>
      <ModelCheck chatId={chatId} />
    </dialog>
  );
}
