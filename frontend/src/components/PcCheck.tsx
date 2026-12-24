import { useState } from 'react';
import { api, errorText } from '@/utils/api';

/** Measure how models run here, as text to send to someone who helps. */
export function PcCheck() {
  const [report, setReport] = useState<string | null>(null);
  const [state, setState] = useState<'idle' | 'running' | 'copied'>('idle');
  const [error, setError] = useState<string | null>(null);

  const run = async () => {
    setState('running');
    setError(null);
    try {
      setReport((await api.post<{ text: string }>('/system/report')).text);
    } catch (caught) {
      setError(errorText(caught));
    }
    setState('idle');
  };
  const copy = async () => {
    await navigator.clipboard.writeText(report ?? '');
    setState('copied');
  };

  return (
    <section className="space-y-2 border-t pt-5">
      <h3 className="text-sm font-medium">Check this PC</h3>
      <p className="text-xs text-muted">
        Shows your hardware, what the engine uses and how fast the loaded model writes, in case
        something is slow. Nothing from your chats is in it, and it stays on this PC until you copy
        it.
      </p>
      <div className="flex gap-2">
        <button className="btn-plain" disabled={state === 'running'} onClick={() => void run()}>
          {state === 'running' ? 'Checking' : 'Check now'}
        </button>
        {report && (
          <button className="btn-plain" onClick={() => void copy()}>
            {state === 'copied' ? 'Copied' : 'Copy'}
          </button>
        )}
      </div>
      {error && (
        <p role="alert" className="text-sm text-bad">
          {error}
        </p>
      )}
      {report && (
        <pre className="max-h-96 overflow-auto rounded-xl border bg-panel p-3 text-xs leading-5" tabIndex={0}>
          {report}
        </pre>
      )}
    </section>
  );
}
