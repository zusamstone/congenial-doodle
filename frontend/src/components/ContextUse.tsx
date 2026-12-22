import { useState } from 'react';
import { ChevronRight } from 'lucide-react';
import { useApp } from '@/state/app';
import type { ChatSummary } from '@/types';
import { errorText } from '@/utils/api';

interface NoteProps {
  chatId: number;
  summary: ChatSummary;
  busy: boolean;
}

/** Marks the place up to which the model sees a summary in place of the messages. */
export function SummaryNote({ chatId, summary, busy }: NoteProps) {
  const { updateSummary } = useApp();
  const [draft, setDraft] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const change = async (text: string | null) => {
    try {
      await updateSummary(chatId, summary.id, text);
      setDraft(null);
      setError(null);
    } catch (caught) {
      setError(errorText(caught));
    }
  };
  return (
    <details className="group rounded-xl border border-dashed px-4 py-2.5 text-sm text-muted">
      <summary className="flex cursor-pointer list-none items-center gap-1.5 select-none hover:text-text">
        <ChevronRight className="size-4 shrink-0 transition-transform group-open:rotate-90" />
        The model sees a summary of everything above this line
      </summary>
      {draft === null ? (
        <p className="mt-2 leading-6 whitespace-pre-wrap">{summary.text}</p>
      ) : (
        <textarea
          autoFocus
          aria-label="Summary"
          className="field mt-2 min-h-48"
          maxLength={50000}
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
        />
      )}
      {error && (
        <p role="alert" className="mt-2 text-bad">
          {error}
        </p>
      )}
      <div className="mt-3 mb-1 flex gap-2">
        {draft === null ? (
          <>
            <button className="btn-plain" disabled={busy} onClick={() => setDraft(summary.text)}>
              Edit summary
            </button>
            <button
              className="btn-plain"
              disabled={busy}
              title="The model sees the messages themselves again. A chat that is still too long gets shortened again."
              onClick={() => void change(null)}
            >
              Undo
            </button>
          </>
        ) : (
          <>
            <button
              className="btn-primary"
              disabled={busy || !draft.trim()}
              onClick={() => void change(draft.trim())}
            >
              Save
            </button>
            <button className="btn-plain" onClick={() => setDraft(null)}>
              Cancel
            </button>
          </>
        )}
      </div>
    </details>
  );
}

/** How full the conversation is, and a way to make room. */
export function ContextUse({ chatId, busy }: { chatId: number; busy: boolean }) {
  const { messages, summaries, engine, shorten } = useApp();
  const shown = messages[chatId] ?? [];
  const last = shown.findLast((message) => message.role === 'assistant');
  const summary = summaries[chatId]?.at(-1);
  const questions = shown.filter((m) => m.role === 'user' && m.id > (summary?.until ?? 0));
  const used = last?.extra?.context_used;
  // A summary made after the last reply changes how much is in use, by an unknown amount.
  const stale = summary && last && new Date(summary.created_at) > new Date(last.created_at);
  const share = used && engine?.context && !stale ? Math.min(1, used / engine.context) : null;
  return (
    <>
      {share !== null && (
        <span title={`${used?.toLocaleString('en')} of ${engine?.context?.toLocaleString('en')} tokens`}>
          {Math.max(1, Math.round(share * 100))}% of the conversation length used
        </span>
      )}
      {questions.length > 1 && (
        <button
          className="underline hover:text-text disabled:no-underline disabled:opacity-60"
          title="The model writes a summary of all but the last question, and sees that instead. Your messages stay here."
          disabled={busy}
          onClick={() => void shorten(chatId)}
        >
          Shorten now
        </button>
      )}
    </>
  );
}
