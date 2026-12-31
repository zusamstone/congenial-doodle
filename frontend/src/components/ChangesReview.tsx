import { useState } from 'react';
import { ChevronRight, TriangleAlert, Undo2 } from 'lucide-react';
import clsx from 'clsx';
import { useApp } from '@/state/app';
import type { FileChange } from '@/types';
import { errorText } from '@/utils/api';

const SIGNS = { same: ' ', added: '+', removed: '-', gap: '' };

function Comparison({ change }: { change: FileChange }) {
  if (!change.lines.length) {
    return (
      <p className="mt-2 text-xs text-muted">
        {change.cut ? 'This change is too large to show.' : 'Only spaces, line ends or an empty file.'}
      </p>
    );
  }
  return (
    <div className="mt-2 max-h-96 overflow-auto rounded-lg border bg-bg py-1.5 font-mono text-xs leading-5" tabIndex={0} role="group" aria-label={`Changes to ${change.path}`}>
      <div className="w-max min-w-full">
        {change.lines.map((line, index) =>
          line.kind === 'gap' ? (
            <div key={index} className="px-3 text-muted" aria-hidden="true">
              ...
            </div>
          ) : (
            <div
              key={index}
              className={clsx(
                'px-3 whitespace-pre',
                line.kind === 'added' && 'bg-good/15',
                line.kind === 'removed' && 'bg-bad/15',
              )}
            >
              <span aria-hidden="true">{SIGNS[line.kind]} </span>
              {line.kind !== 'same' && <span className="sr-only">{line.kind}: </span>}
              {line.text}
            </div>
          ),
        )}
        {change.cut && <div className="px-3 text-muted">There are more changes than fit here.</div>}
      </div>
    </div>
  );
}

function Counts({ change }: { change: FileChange }) {
  return (
    <span className="text-xs text-muted">
      {change.new && 'New file, '}
      {change.added} added, {change.removed} removed
    </span>
  );
}

/** What the model wants to change in the workspace, for the person to decide. */
export function ChangesReview({ chatId, busy }: { chatId: number; busy: boolean }) {
  const { workspaces, decideChange } = useApp();
  const [deciding, setDeciding] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { waiting = [], kept = [] } = workspaces[chatId] ?? {};
  if (!waiting.length && !kept.length) return null;

  const decide = async (changes: FileChange[], action: 'keep' | 'discard' | 'undo') => {
    setDeciding(true);
    setError(null);
    const problems: string[] = [];
    for (const change of changes) {
      try {
        await decideChange(chatId, change.id, action);
      } catch (caught) {
        problems.push(errorText(caught));
      }
    }
    if (problems.length) setError(problems.join(' '));
    setDeciding(false);
  };
  const off = busy || deciding;
  return (
    <section aria-label="Changes to your files" className="card p-4">
      {waiting.length > 0 && (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <div className="mr-auto">
              <h2 className="font-semibold">
                {waiting.length === 1 ? '1 file would change' : `${waiting.length} files would change`}
              </h2>
              <p className="text-xs text-muted">
                {busy
                  ? 'You can decide when the reply is finished.'
                  : 'Nothing is written to your files until you keep it.'}
              </p>
            </div>
            {waiting.length > 1 && (
              <>
                <button className="btn-plain" disabled={off} onClick={() => void decide(waiting, 'discard')}>
                  Discard all
                </button>
                <button className="btn-primary" disabled={off} onClick={() => void decide(waiting, 'keep')}>
                  Keep all
                </button>
              </>
            )}
          </div>
          <ul className="mt-3 space-y-4 border-t pt-3">
            {waiting.map((change) => (
              <li key={change.id}>
                <div className="flex flex-wrap items-center gap-2">
                  <div className="mr-auto min-w-0">
                    <h3 className="text-sm font-medium break-all">{change.path}</h3>
                    <Counts change={change} />
                  </div>
                  <button
                    className="btn-plain" disabled={off} aria-label={`Discard ${change.path}`}
                    onClick={() => void decide([change], 'discard')}
                  >
                    Discard
                  </button>
                  <button
                    className={waiting.length === 1 ? 'btn-primary' : 'btn-plain'} disabled={off}
                    aria-label={`Keep ${change.path}`} onClick={() => void decide([change], 'keep')}
                  >
                    Keep
                  </button>
                </div>
                {change.loses_most && (
                  <p className="mt-2 flex items-center gap-2 text-sm text-warn">
                    <TriangleAlert className="size-4 shrink-0" aria-hidden="true" />
                    This removes most of what is in the file.
                  </p>
                )}
                <Comparison change={change} />
              </li>
            ))}
          </ul>
        </>
      )}
      {error && (
        <p role="alert" className="mt-3 text-sm text-bad">
          {error}
        </p>
      )}
      {kept.length > 0 && (
        <details className={clsx('group text-sm text-muted', waiting.length > 0 && 'mt-4 border-t pt-3')}>
          <summary className="flex cursor-pointer list-none items-center gap-1.5 select-none hover:text-text">
            {kept.length === 1 ? 'You kept 1 change' : `You kept ${kept.length} changes`}
            <ChevronRight className="size-4 transition-transform group-open:rotate-90" />
          </summary>
          <ul className="mt-2 space-y-3">
            {kept.map((change) => (
              <li key={change.id}>
                <div className="flex items-center gap-2">
                  <div className="mr-auto min-w-0">
                    <span className="mr-2 break-all text-text">{change.path}</span>
                    <Counts change={change} />
                  </div>
                  <button
                    className="btn-plain" disabled={off} aria-label={`Undo ${change.path}`}
                    onClick={() => void decide([change], 'undo')}
                  >
                    <Undo2 className="size-4" aria-hidden="true" /> Undo
                  </button>
                </div>
                <Comparison change={change} />
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}
